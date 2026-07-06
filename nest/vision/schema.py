"""The canonical grounded vision output contract (shared by every G10 engine).

The tournament finalists differ in their PROMPT STRATEGY + PIPELINE, not their output
shape: every engine returns this same per-image ``VisionResult`` so the store, the
Vision Lab, and the listing aggregation are engine-agnostic. Honesty is baked into the
contract (I2): every feature carries ``basis`` (observed vs inferred) + ``confidence``
+ ``cue`` (the visual evidence); an unseen feature is simply absent (tri-state); the
appeal score is labelled subjective (I5).
"""
from __future__ import annotations

# Controlled vocabularies (documented; engines map onto them).
ROOM_TYPES = ("kitchen", "bathroom", "bedroom", "living_room", "dining", "exterior",
              "building_common", "view", "floorplan", "other")
BASIS = ("observed", "inferred")
# Red flags — honesty cuts both ways (I2): the engine must surface the bad.
RED_FLAGS = ("dark", "cramped", "water_damage", "mold", "awkward_layout",
             "dated_bathroom", "dated_kitchen", "no_natural_light", "poor_condition",
             "clutter", "obstructed_view", "small_room")

# The strict single-image JSON schema (OpenAI structured-output, strict mode: every
# property required, additionalProperties false). Engines may prepend their own
# instructions but request THIS shape so grounding stays uniform.
FEATURE_ITEM = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "value", "basis", "confidence", "cue"],
    "properties": {
        "name": {"type": "string", "description": "e.g. natural_light, condition, hardwood_floors, dishwasher, outdoor_space, view_quality, layout"},
        "value": {"type": "string", "description": "the observed value, e.g. bright / renovated / present / stainless"},
        "basis": {"type": "string", "enum": list(BASIS)},
        "confidence": {"type": "number", "description": "0..1"},
        "cue": {"type": "string", "description": "the specific visual evidence in THIS photo"},
    },
}

RED_FLAG_ITEM = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "basis", "confidence", "cue"],
    "properties": {
        "name": {"type": "string"},
        "basis": {"type": "string", "enum": list(BASIS)},
        "confidence": {"type": "number"},
        "cue": {"type": "string"},
    },
}

VISION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["room_type", "caption", "features", "red_flags", "appeal"],
    "properties": {
        "room_type": {"type": "string", "enum": list(ROOM_TYPES)},
        "caption": {"type": "string", "description": "a rich, GROUNDED description of exactly what is in this photo"},
        "features": {"type": "array", "items": FEATURE_ITEM},
        "red_flags": {"type": "array", "items": RED_FLAG_ITEM},
        "appeal": {
            "type": "object", "additionalProperties": False,
            "required": ["score", "confidence", "cues"],
            "properties": {
                "score": {"type": "number", "description": "0..100 SUBJECTIVE visual-appeal estimate (labelled, NOT a ranking input)"},
                "confidence": {"type": "number"},
                "cues": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
}


# Grafts the head-judge folds into EVERY finalist (the "universal corrections"):
# vision has no exogenous ground truth, so axes that are inherently a JUDGMENT (not a
# pixel) can never be basis='observed'; and the model's confident-but-wrong-observation
# failure mode is bounded by capping confidence on fine material/appliance calls.
INFERRED_AXES = frozenset({"condition", "natural_light", "view_quality", "layout",
                           "renovated", "quiet", "spaciousness"})
CAPPED_OBSERVED_AXES = frozenset({"finishes", "appliances", "materials"})
_INFERRED_CAP = 0.7
_MATERIAL_OBSERVED_CAP = 0.7

# Verbal confidence ladder (graft from Ansel): map words -> numbers in code, so the
# model reasons in calibrated language and Python owns the number.
CONFIDENCE_WORDS = {"certain": 0.95, "probable": 0.75, "likely": 0.75,
                    "possible": 0.55, "guess": 0.35, "unsure": 0.35, "cannot_tell": None}


def confidence_value(raw):
    """Coerce a confidence (a 0..1 number OR a ladder word) to a float or None."""
    if isinstance(raw, str):
        return CONFIDENCE_WORDS.get(raw.strip().lower(), _clamp01(raw))
    return _clamp01(raw)


def apply_corrections(features):
    """The universal grafts, applied to a normalized feature list: force inherently-
    inferential axes to basis='inferred'; cap inferred confidence and fine
    material/appliance OBSERVED confidence at 0.7 (bounds the confident-wrong-observation
    failure the refuter identified). Mutates + returns the list."""
    for f in features or []:
        name = (f.get("name") or "").strip().lower()
        if name in INFERRED_AXES and f.get("basis") == "observed":
            f["basis"] = "inferred"
        if f.get("basis") == "inferred" and f.get("confidence") is not None:
            f["confidence"] = min(f["confidence"], _INFERRED_CAP)
        elif f.get("basis") == "observed" and name in CAPPED_OBSERVED_AXES and f.get("confidence") is not None:
            f["confidence"] = min(f["confidence"], _MATERIAL_OBSERVED_CAP)
    return features


def _clamp01(x):
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return None


def normalize_result(raw, media_id=None):
    """Coerce a raw model dict into the canonical ``VisionResult``, dropping anything
    malformed (honesty over completeness: a broken feature is dropped, never guessed).
    Always returns a dict — ``parse_status='raw_only'`` when nothing usable came back."""
    if not isinstance(raw, dict):
        return {"media_id": media_id, "room_type": "", "caption": "", "features": [],
                "red_flags": [], "appeal": None, "parse_status": "raw_only"}

    room = str(raw.get("room_type") or "").strip().lower()
    if room not in ROOM_TYPES:
        room = "other" if room else ""

    features = []
    for f in raw.get("features") or []:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name") or "").strip()
        if not name:
            continue
        basis = str(f.get("basis") or "").strip().lower()
        features.append({
            "name": name,
            "value": str(f.get("value") or "").strip(),
            "basis": basis if basis in BASIS else "inferred",   # default to the humbler label
            "confidence": _clamp01(f.get("confidence")),
            "cue": str(f.get("cue") or "").strip(),
        })

    red = []
    for f in raw.get("red_flags") or []:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name") or "").strip()
        if not name:
            continue
        basis = str(f.get("basis") or "").strip().lower()
        red.append({
            "name": name,
            "basis": basis if basis in BASIS else "inferred",
            "confidence": _clamp01(f.get("confidence")),
            "cue": str(f.get("cue") or "").strip(),
        })

    appeal = None
    a = raw.get("appeal")
    if isinstance(a, dict):
        try:
            score = float(a.get("score"))
        except (TypeError, ValueError):
            score = None
        if score is not None:
            appeal = {"score": max(0.0, min(100.0, score)), "basis": "subjective",
                      "confidence": _clamp01(a.get("confidence")),
                      "cues": [str(c) for c in (a.get("cues") or []) if c]}

    caption = str(raw.get("caption") or "").strip()
    status = "analyzed" if (caption or features or room) else "raw_only"
    return {"media_id": media_id, "room_type": room, "caption": caption,
            "features": features, "red_flags": red, "appeal": appeal, "parse_status": status}
