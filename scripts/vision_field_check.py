"""G20 §1 — the $0 check: could the EXISTING photo readings fill Alyssa's empty preference fields,
and how often do they agree with the values we already know?

USAGE
-----
    python -I scripts/vision_field_check.py data/nest.db            # JSON report on stdout

Read-only: the database is opened with ``mode=ro`` and no API is called. It reads the LATEST
``vision_ledger_v1`` reading of every photo (``media_vision`` is append-only), maps it onto the
fields with keyword rules, and compares the result with the stored field values. Those stored
values come mostly from G18 (a model reading the listing description), so the report measures
AGREEMENT between photos and descriptions, not accuracy.

What each field's "call" means (only presence is ever called; absence is reported, never filled):

- ``has_bedroom_window``: an observed window feature in a ``bedroom`` photo.
- ``dishwasher``: an observed dishwasher in a unit-room photo.
- ``walkup_or_elevator``: an observed elevator anywhere -> ``elevator`` (photos never prove a walk-up).
- ``laundry``: an observed washer / dryer / laundry feature; a ``building_common`` photo ->
  ``in_building``, a unit-room photo (including ``other``) -> ``in_unit``. Counting ``other`` as a
  unit room is exactly the triage failure G20 layer 0 exists to fix.
- ``good_light``: the mean of the ``natural_light`` readings, bright = +1, moderate-to-bright = +0.5,
  moderate = 0, dim = -1; >= 0.5 -> True, <= -0.5 -> False. Two variants: all main rooms, and
  living room + bedroom only (the second rule was chosen after seeing the data).

The ``other_triage`` block is a caption-keyword estimate of what the ``other`` bucket holds — an
estimate, not a classifier. Results as of 2026-10-16 are recorded in evolution/G20-photo-answers.md.
"""
import collections
import json
import re
import sqlite3
import sys

ENGINE = "vision_ledger_v1"
UNIT_ROOMS = {"kitchen", "bathroom", "bedroom", "living_room", "dining", "other"}
LIGHT_VARIANTS = {
    "good_light (all main rooms)": {"living_room", "bedroom", "kitchen", "dining"},
    "good_light (living room + bedroom only)": {"living_room", "bedroom"},
}
NEG = re.compile(r"\b(no|not|without|absent|none|missing|lack|lacks|unclear|cannot)\b")
EXTERIOR = re.compile(r"storefront|facade|façade|sidewalk|street|awning|curb|parked car|fire escape|"
                      r"exterior|signage|brick building")
COMMON = re.compile(r"lobby|mailbox|elevator|laundry room|gym|fitness|roof ?deck|rooftop|lounge|"
                    r"vestibule|stairwell|common|package|corridor with (apartment|unit) doors")
UNIT = re.compile(r"\bbed\b|sofa|couch|stove|range|refrigerator|toilet|bathtub|shower|closet|wardrobe|"
                  r"desk|kitchen|living room|bedroom")


def _text(f):
    return ((f.get("name") or "") + " " + (f.get("value") or "")).lower()


def light_class(value):
    """A natural_light reading -> +1 / +0.5 / 0 / -1, or None when it says nothing usable."""
    v = (value or "").lower()
    if re.search(r"\b(limited|dim|dark|low|poor|minimal|primarily artificial|no obvious|no natural|no window)", v):
        return -1.0
    if re.search(r"moderate to (good|bright|abundant|ample)", v):
        return 0.5
    if "moderate" in v:
        return 0.0
    if re.search(r"\b(abundant|ample|bright|good|plenty|strong|sunny|excellent|well[- ]lit|generous)", v):
        return 1.0
    return None


def _latest_analyzed(conn):
    latest = {}
    for r in conn.execute("SELECT * FROM media_vision WHERE engine=? ORDER BY id", (ENGINE,)):
        latest[r["media_id"]] = r                    # newer id overwrites -> the latest reading
    return [r for r in latest.values() if r["parse_status"] == "analyzed"]


def _known_values(conn):
    known = {}
    for r in conn.execute("SELECT id, laundry, walkup_or_elevator, attributes FROM listings"):
        a = json.loads(r["attributes"] or "{}")
        known[r["id"]] = {
            "has_bedroom_window": a.get("has_bedroom_window"),
            "dishwasher": a.get("dishwasher"),
            "good_light": a.get("good_light"),
            "laundry": None if r["laundry"] in (None, "unknown") else r["laundry"],
            "walkup_or_elevator": (None if r["walkup_or_elevator"] in (None, "unknown")
                                   else r["walkup_or_elevator"]),
        }
    return known


def _calls(rows):
    """{field: {listing_id: value}} — only listings where the photos make a call."""
    ev = collections.defaultdict(lambda: collections.defaultdict(list))
    light = {name: collections.defaultdict(list) for name in LIGHT_VARIANTS}
    for r in rows:
        lid, rt = r["listing_id"], (r["room_type"] or "")
        for f in json.loads(r["features_json"] or "[]"):
            if f.get("_red"):
                continue
            t, observed = _text(f), f.get("basis") == "observed"
            if observed and not NEG.search(t):
                if rt == "bedroom" and "window" in t:
                    ev["has_bedroom_window"][lid].append(True)
                if "dishwasher" in t and rt in UNIT_ROOMS:
                    ev["dishwasher"][lid].append(True)
                if "elevator" in t:
                    ev["walkup_or_elevator"][lid].append("elevator")
                if re.search(r"\b(washer|dryer|washing machine|laundry)\b", t) and "dishwasher" not in t:
                    if rt == "building_common":
                        ev["laundry"][lid].append("in_building")
                    elif rt in UNIT_ROOMS:
                        ev["laundry"][lid].append("in_unit")
            if "natural light" in t.replace("_", " "):
                lc = light_class(f.get("value"))
                for name, rooms in LIGHT_VARIANTS.items():
                    if lc is not None and rt in rooms:
                        light[name][lid].append(lc)

    calls = {
        "has_bedroom_window": {lid: True for lid in ev["has_bedroom_window"]},
        "dishwasher": {lid: True for lid in ev["dishwasher"]},
        "walkup_or_elevator": {lid: "elevator" for lid in ev["walkup_or_elevator"]},
        "laundry": {lid: ("in_unit" if "in_unit" in v else "in_building") for lid, v in ev["laundry"].items()},
    }
    for name, per in light.items():
        calls[name] = {}
        for lid, xs in per.items():
            m = sum(xs) / len(xs)
            if m >= 0.5 or m <= -0.5:
                calls[name][lid] = m >= 0.5
    return calls


def main(db):
    conn = sqlite3.connect("file:" + db + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = _latest_analyzed(conn)
    known = _known_values(conn)
    rooms = collections.defaultdict(collections.Counter)
    for r in rows:
        rooms[r["listing_id"]][r["room_type"] or ""] += 1
    with_vision = sorted(set(rooms) & set(known))

    feat_names, red_names = collections.Counter(), collections.Counter()
    for r in rows:
        for f in json.loads(r["features_json"] or "[]"):
            (red_names if f.get("_red") else feat_names)[(f.get("name") or "").strip().lower()] += 1

    report = {
        "photos": len(rows), "listings_with_readings": len(with_vision),
        "vocabulary": {"features": sum(feat_names.values()), "feature_names": len(feat_names),
                       "feature_names_seen_once": sum(1 for v in feat_names.values() if v == 1),
                       "red_flags": sum(red_names.values()), "red_flag_names": len(red_names)},
        "room_types": dict(collections.Counter(r["room_type"] or "" for r in rows)),
        "fields": {},
    }
    calls = _calls(rows)
    for name, called in calls.items():
        field = "good_light" if name.startswith("good_light") else name
        called = {lid: v for lid, v in called.items() if lid in known}
        both = [(lid, known[lid][field], v) for lid, v in called.items() if known[lid][field] is not None]
        report["fields"][name] = {
            "known_of_all_listings": sum(1 for v in known.values() if v[field] is not None),
            "photos_make_a_call": len(called),
            "call_values": dict(collections.Counter(str(v) for v in called.values())),
            "fills_an_unknown": sum(1 for lid in called if known[lid][field] is None),
            "overlap_with_known": len(both),
            "agree": sum(1 for b in both if b[1] == b[2]),
            "disagree": [{"listing": b[0], "known": b[1], "photos": b[2]} for b in both if b[1] != b[2]],
        }
    # A room in view with no call is NOT a "no" (G20 D4): reported so nobody fills it as one.
    report["absence_is_not_no"] = {
        "kitchen_shown_no_dishwasher_seen": sum(1 for lid in with_vision if rooms[lid].get("kitchen")
                                                and lid not in calls["dishwasher"]),
        "bedroom_shown_no_window_seen": sum(1 for lid in with_vision if rooms[lid].get("bedroom")
                                            and lid not in calls["has_bedroom_window"]),
    }
    tri = collections.Counter()
    for r in rows:
        if (r["room_type"] or "") == "other":
            cap = (r["caption"] or "").lower()
            tri["exterior" if EXTERIOR.search(cap) else "building_common" if COMMON.search(cap)
                else "in_unit" if UNIT.search(cap) else "unclear"] += 1
    report["other_triage_keyword_estimate"] = dict(tri)
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
