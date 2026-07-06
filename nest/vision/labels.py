"""Hand-labeled vision ground truth (G10) — a human inspected these photos.

The director chose "self-labeled subset + adversarial check" for the corpus report.
This is the labeled subset: a person looked at each photo and recorded its room type
+ clearly-visible feature tokens (+ a few tokens KNOWN to be absent, to catch a
confident-but-wrong observation — e.g. a claimed dishwasher in a kitchen that has none).

``room_type`` is omitted for genuinely ambiguous shots (a studio, a leasing-office
table) so an engine is not penalized for a defensible call. ``observed`` tokens are
lowercase substrings matched against an engine's observed feature (name + value);
``not_present`` tokens, if claimed observed, count as a grounding miss. This set scores
room accuracy + observed-feature precision; the adversarial re-read covers the wider
sample. English-only (I8).
"""

VISION_LABELS = [
    {"media_id": 471, "room_type": "exterior",
     "observed": ["brick", "building", "lawn", "window", "tree"]},
    {"media_id": 1156, "room_type": "kitchen",
     "observed": ["stainless", "dishwasher", "refrigerator", "stove", "cabinet", "backsplash", "wood"]},
    {"media_id": 551, "room_type": "building_common",
     "observed": ["terrace", "tile", "chair", "sky", "outdoor"]},
    {"media_id": 3728, "room_type": "kitchen",
     "observed": ["cabinet", "refrigerator", "stove", "window", "wood"],
     "not_present": ["dishwasher"]},
    {"media_id": 2052, "room_type": "kitchen",
     "observed": ["stainless", "dishwasher", "refrigerator", "stove", "microwave", "cabinet", "backsplash", "wood"]},
    {"media_id": 2186, "room_type": "",
     "observed": ["table", "chair", "wood", "plant"],
     "not_present": ["refrigerator", "stove"]},
    {"media_id": 242, "room_type": "kitchen",
     "observed": ["cabinet", "refrigerator", "stove", "microwave", "backsplash", "wood", "tile"],
     "not_present": ["dishwasher"]},
    {"media_id": 13, "room_type": "living_room",
     "observed": ["hardwood", "window", "radiator", "molding"]},
    {"media_id": 273, "room_type": "bedroom",
     "observed": ["hardwood", "window"]},
    {"media_id": 2170, "room_type": "",
     "observed": ["wood", "beam", "unfinished"]},
    {"media_id": 3514, "room_type": "",
     "observed": ["refrigerator", "stove", "microwave", "cabinet", "table", "bed", "tile"]},
    {"media_id": 1389, "room_type": "bedroom",
     "observed": ["bed", "window", "carpet", "fan", "curtain"]},
    {"media_id": 1986, "room_type": "kitchen",
     "observed": ["cabinet", "microwave", "stove", "hardwood", "window", "granite"]},
    {"media_id": 972, "room_type": "living_room",
     "observed": ["hardwood", "window", "radiator"]},
]
