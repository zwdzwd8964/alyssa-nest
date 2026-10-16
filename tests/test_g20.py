"""G20 — photos answer Alyssa's questions: the shared questionnaire contract, the field proposals, the
five tournament sub-methods and the tournament scorer (evolution/G20-photo-answers.md).

Load-bearing (I2 / D4 / D5 / D10 / INV-1):

- the contract drops what it cannot trust (off-enum, wrong class, duplicates) and downgrades an
  ``absent`` whose room is not mostly in frame — not seeing a thing is not its absence;
- presence proposes a fill, absence and deal-breaker triggers are HELD, photos never propose
  ``laundry=none`` or ``walkup``; building and surroundings photos count at 0.2 and can never carry a
  unit judgment alone;
- every sub-method returns the same contract; the verifier passes can only DEMOTE;
- the entrants stay out of the Lab's "all engines" loops (no unasked spend) and running one changes no
  score — nothing here writes a field (the writer comes after the Human picks a survivor).
"""
import json

import pytest

from nest import db
from nest.models import Listing
from nest.scoring import get_engine
from nest.seed import default_preferences
from nest.vision import analyze_listing, available_vision_engines, get_vision_engine
from nest.vision import answers as va
from nest.vision import engines as vengines
from nest.vision import qa_eval
from nest.vision import questionnaire as qa
from nest.vision import store as vstore
from nest.vision.qa_engines import QA_ENGINES

# --- helpers -----------------------------------------------------------------------------------


def photo(cls, room="none", answers=None, summary="a photo"):
    return {"photo_class": cls, "room": room, "summary": summary,
            "answers": [{"question": q, "answer": a, "cue": "cue for " + q, "confidence": "probable"}
                        for q, a in (answers or {}).items()]}


def res(cls, room="", answers=None, media_id=1):
    """A normalized result as the store holds it."""
    return qa.normalize(photo(cls, room or "none", answers), media_id)


KITCHEN_DW = photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present",
                                             "residential_washer_or_dryer": "not_in_view"})
SHARED_LAUNDRY = photo("common_area", "laundry_room", {"shared_laundry": "present", "elevator": "not_in_view"})


class FakeQA:
    """Scripted provider: answers by the call's step (the purpose suffix)."""

    name = "fake"
    model = "gpt-5-mini"

    def __init__(self, photo_payload=None, verdict=None, text=None, triage=None, ask=None):
        self.photo_payload = photo_payload or KITCHEN_DW
        self.verdict = verdict
        self.text = text
        self.triage = triage
        self.ask = ask
        self.calls = []
        self.systems, self.labels, self.users = [], [], []

    def available(self, settings=None):
        return True

    def complete_vision(self, repo, purpose, image_paths, system, user_text, schema=None,
                        listing_id=None, media_id=None, image_labels=None):
        step = purpose.split(":")[2] if purpose.count(":") >= 2 else ""
        self.calls.append((step, len(image_paths or [])))
        self.systems.append(system)
        self.labels.append(image_labels)
        self.users.append(user_text)
        if step in ("check", "refute"):
            return self.verdict
        if step == "triage":
            return self.triage or {k: self.photo_payload[k] for k in ("photo_class", "room", "summary")}
        if step == "ask":
            return self.ask or {"answers": self.photo_payload["answers"]}
        if step == "listing":
            return {"photos": [dict(self.photo_payload, photo_index=i) for i in range(len(image_paths))]}
        return json.loads(json.dumps(self.photo_payload))

    def complete_text(self, repo, purpose, system, user_text, listing_id=None, media_id=None, step=None):
        self.calls.append(("text", 0))
        return self.text


def _listing_with_photos(repo, tmp_path, n=1):
    lid = repo.add_listing(Listing(address="A", rent=2500, is_no_fee=True))
    conn = db.connect()
    ids = []
    for i in range(n):
        img = tmp_path / ("p%d.webp" % i)
        img.write_bytes(b"RIFF0000WEBPVP8 fake-bytes-%d" % i)
        cur = conn.execute("INSERT INTO listing_media (listing_id, source_url, variant, local_path, download_status, "
                           "created_at, position) VALUES (?,?,?,?,?,?,?)",
                           (lid, "http://x/p%d.webp" % i, "gallery", str(img), "done", "now", i))
        ids.append(cur.lastrowid)
    conn.commit()
    conn.close()
    return lid, ids


def _media(repo, lid):
    conn = db.connect()
    try:
        return vengines._gallery_media(conn, lid)
    finally:
        conn.close()


# --- the contract ----------------------------------------------------------------------------


def test_contract_keeps_applicable_answers_and_drops_the_rest():
    raw = photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present"})
    raw["answers"] += [
        {"question": "elevator", "answer": "present", "cue": "", "confidence": "certain"},       # wrong class
        {"question": "windows", "answer": "2", "cue": "", "confidence": "certain"},             # not a kitchen q
        {"question": "room_in_full", "answer": "most_of_room", "cue": "", "confidence": "certain"},  # agreeing dup
        {"question": "residential_washer_or_dryer", "answer": "maybe", "cue": "", "confidence": "x"},  # off-enum
    ]
    r = qa.normalize(raw, 7)
    assert r["parse_status"] == "analyzed" and r["room_type"] == "unit_room:kitchen"
    assert qa.answers_of(r) == {"room_in_full": "most_of_room", "dishwasher": "present"}
    assert all(f["basis"] == "observed" for f in r["features"])


def test_a_reader_that_contradicts_itself_is_not_trusted_on_that_question():
    raw = photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present"})
    raw["answers"].append({"question": "dishwasher", "answer": "absent", "cue": "", "confidence": "certain"})
    assert "dishwasher" not in qa.answers_of(qa.normalize(raw))           # neither answer survives


def test_a_studio_main_room_never_proves_an_absence_d17():
    r = qa.normalize(photo("unit_room", "studio_main", {"room_in_full": "most_of_room", "dishwasher": "absent",
                                                        "bedroom_window": "absent"}))
    got = qa.answers_of(r)
    assert got["dishwasher"] == "not_in_view" and got["bedroom_window"] == "not_in_view"
    assert all("D17" in f["cue"] for f in r["features"] if f["name"] in ("dishwasher", "bedroom_window"))
    seen = qa.normalize(photo("unit_room", "studio_main", {"bedroom_window": "present"}))
    assert qa.answers_of(seen)["bedroom_window"] == "present"            # presence still counts
    assert "has_bedroom_window" not in _agg(r)["proposals"]


def test_a_unit_room_of_a_shared_kind_is_unclear():
    r = qa.normalize(photo("unit_room", "laundry_room", {"residential_washer_or_dryer": "present"}))
    assert r["room_type"] == "unclear" and r["features"] == [] and "laundry" not in _agg(r)["proposals"]


def test_absent_is_downgraded_unless_the_room_is_mostly_in_frame():
    part = qa.normalize(photo("unit_room", "kitchen", {"room_in_full": "part_of_room", "dishwasher": "absent"}))
    assert qa.answers_of(part)["dishwasher"] == "not_in_view"
    assert "downgraded" in [f for f in part["features"] if f["name"] == "dishwasher"][0]["cue"]
    none = qa.normalize(photo("unit_room", "bedroom", {"bedroom_window": "absent"}))       # in-frame unknown
    assert qa.answers_of(none)["bedroom_window"] == "not_in_view"
    full = qa.normalize(photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "absent"}))
    assert qa.answers_of(full)["dishwasher"] == "absent"


def test_classes_rooms_and_raw_only():
    assert qa.normalize(None)["parse_status"] == "raw_only"
    assert qa.normalize({"summary": "no class"})["parse_status"] == "raw_only"
    assert qa.normalize(photo("spaceship"))["parse_status"] == "raw_only"   # unknown class: retried, not guessed
    assert qa.normalize(photo("unclear"))["room_type"] == "unclear"
    assert qa.normalize(photo("common_area", "sauna"))["room_type"] == "common_area:other_common"
    for room in ("garage", "none", ""):                                  # a unit room that is no unit room
        bad = qa.normalize(photo("unit_room", room, {"residential_washer_or_dryer": "present"}))
        assert bad["room_type"] == "unclear" and "laundry" not in _agg(bad)["proposals"]
    assert qa.normalize(photo("common_area", "kitchen", {"elevator": "present"}))["room_type"] == "unclear"
    for c in ("render", "graphic_or_map", "unclear", "floor_plan"):
        assert qa.applicable(c, "") == []                               # they can never vote
    assert qa.parse_room_type("unit_room:kitchen") == ("unit_room", "kitchen")
    assert qa.parse_room_type("exterior") == ("exterior", "")


def test_weights_are_interior_first_d10():
    assert qa.weight("unit_room") == 1.0
    for c in ("common_area", "exterior", "window_view", "street"):
        assert qa.weight(c) == qa.SURROUNDINGS_WEIGHT == 0.2
    for c in ("render", "graphic_or_map", "unclear", "floor_plan"):
        assert qa.weight(c) == 0.0


def _strict(schema):
    if schema.get("type") == "object":
        assert schema.get("additionalProperties") is False
        assert set(schema["required"]) == set(schema["properties"])
        for sub in schema["properties"].values():
            _strict(sub)
    if schema.get("type") == "array":
        _strict(schema["items"])


def test_every_schema_is_strict():
    from nest.vision.qa_engines import VERIFY_SCHEMA
    for s in (qa.PHOTO_SCHEMA, qa.TRIAGE_SCHEMA, qa.ANSWERS_SCHEMA, qa.listing_schema(5), VERIFY_SCHEMA):
        _strict(s)


# --- answers -> field proposals --------------------------------------------------------------


def _agg(*results):
    return va.aggregate(list(results))


def test_bedroom_window_presence_fills_absence_is_held_disagreement_is_a_conflict():
    seen = res("unit_room", "bedroom", {"room_in_full": "part_of_room", "bedroom_window": "present"}, 1)
    gone = res("unit_room", "bedroom", {"room_in_full": "most_of_room", "bedroom_window": "absent"}, 2)
    assert _agg(seen)["proposals"]["has_bedroom_window"] == {
        "value": True, "state": "fill", "reason": "bedroom window seen", "media_ids": [1],
        "cues": ["cue for bedroom_window"]}
    held = _agg(gone)["proposals"]["has_bedroom_window"]
    assert held["value"] is False and held["state"] == "hold"            # D4 + D5
    both = _agg(seen, gone)
    assert "has_bedroom_window" not in both["proposals"] and "has_bedroom_window" in both["conflicts"]


def test_dishwasher_and_downgraded_absence():
    assert _agg(qa.normalize(KITCHEN_DW, 1))["proposals"]["dishwasher"]["state"] == "fill"
    partial = res("unit_room", "kitchen", {"room_in_full": "part_of_room", "dishwasher": "absent"})
    assert "dishwasher" not in _agg(partial)["proposals"]                # not seen is not "no"


def test_laundry_in_unit_beats_shared_and_never_none():
    shared = qa.normalize(SHARED_LAUNDRY, 1)
    unit = res("unit_room", "hall_or_closet", {"residential_washer_or_dryer": "present"}, 2)
    assert _agg(shared)["proposals"]["laundry"]["value"] == "in_building"
    assert _agg(shared, unit)["proposals"]["laundry"]["value"] == "in_unit"
    no_wd = res("unit_room", "kitchen", {"room_in_full": "most_of_room", "residential_washer_or_dryer": "absent"})
    assert "laundry" not in _agg(no_wd)["proposals"]
    # a shared laundry room the reader filed as a unit room is the §1 failure: the class decides
    misfiled = res("unit_room", "other", {"residential_washer_or_dryer": "present"})
    assert misfiled["room_type"] == "unclear" and "laundry" not in _agg(misfiled)["proposals"]


def test_elevator_only_from_a_common_area_and_never_walkup():
    lift = res("common_area", "lobby", {"elevator": "present", "shared_laundry": "not_in_view"})
    assert _agg(lift)["proposals"]["walkup_or_elevator"]["value"] == "elevator"
    nothing = res("common_area", "hallway", {"elevator": "not_in_view"})
    assert "walkup_or_elevator" not in _agg(nothing)["proposals"]


def test_light_is_held_until_reconfirmed_and_surroundings_count_at_point_two(monkeypatch):
    bright = res("unit_room", "living_room", {"natural_light": "bright"}, 1)
    dim = res("unit_room", "bedroom", {"natural_light": "dim"}, 2)
    view = res("window_view", "", {"outlook": "open_sky"}, 3)
    moderate = res("unit_room", "living_room", {"natural_light": "moderate"}, 4)
    p = _agg(bright)["proposals"]["good_light"]
    assert p["value"] is True and p["state"] == "hold"                    # §3.10: not yet re-confirmed
    monkeypatch.setattr(va, "LIGHT_AUTOFILL", True)
    assert _agg(bright)["proposals"]["good_light"]["state"] == "fill"
    assert _agg(dim)["proposals"]["good_light"] == {**_agg(dim)["proposals"]["good_light"], "value": False,
                                                    "state": "hold"}
    assert "good_light" not in _agg(view)["proposals"]                   # surroundings never carry it alone
    mixed = _agg(moderate, view)                                         # (0*1 + 1*0.2) / 1.2 = 0.167
    assert mixed["light"]["score"] == pytest.approx(0.167, abs=0.001) and "good_light" not in mixed["proposals"]
    kitchen = res("unit_room", "kitchen", {"room_in_full": "most_of_room"})
    assert _agg(kitchen)["light"]["unit_votes"] == 0                     # kitchens never vote


def test_surroundings_can_weaken_but_never_carry_or_flip_light():
    moderate = res("unit_room", "living_room", {"natural_light": "moderate"}, 1)
    views = [res("window_view", "", {"outlook": "open_sky"}, 10 + i) for i in range(8)]
    many = _agg(moderate, *views)                                        # combined 0.89, unit alone 0
    assert many["light"]["score"] > 0.5 and many["light"]["unit_score"] == 0.0
    assert "good_light" not in many["proposals"]                         # eight sky views cannot carry it
    bright = res("unit_room", "bedroom", {"natural_light": "bright"}, 2)
    walls = [res("window_view", "", {"outlook": "wall_close"}, 20 + i) for i in range(5)]
    weakened = _agg(bright, *walls)                                      # (1 - 1) / 2 = 0: pulled under
    assert "good_light" not in weakened["proposals"]
    dim = res("unit_room", "bedroom", {"natural_light": "dim"}, 3)
    p = _agg(bright, res("unit_room", "living_room", {"natural_light": "bright"}, 4), dim)["proposals"]
    assert "good_light" not in p                                         # (1 + 1 - 1) / 3 = 0.33
    p = _agg(bright, res("unit_room", "living_room", {"natural_light": "bright"}, 4),
             res("unit_room", "living_room", {"natural_light": "moderate"}, 5))["proposals"]["good_light"]
    assert p["value"] is True and p["media_ids"] == [2, 4]               # cites only the photos that support it


def test_ground_floor_busy_street_is_always_held():
    ground_busy = res("exterior", "", {"unit_floor": "ground", "street": "busy_avenue"}, 1)
    high = res("window_view", "", {"unit_floor": "high", "street": "unclear", "outlook": "open_sky"}, 2)
    p = _agg(ground_busy)["proposals"]["ground_floor_busy_street"]
    assert p["value"] is True and p["state"] == "hold"
    assert _agg(high)["proposals"]["ground_floor_busy_street"] == {
        **_agg(high)["proposals"]["ground_floor_busy_street"], "value": False, "state": "hold"}
    assert "ground_floor_busy_street" in _agg(ground_busy, high)["conflicts"]
    rear = res("window_view", "", {"unit_floor": "unclear", "street": "courtyard_or_rear"}, 3)
    both = _agg(ground_busy, rear)                                       # the street itself is disputed
    assert "ground_floor_busy_street" not in both["proposals"]
    assert both["conflicts"]["ground_floor_busy_street"]["reason"] == "photos disagree on the street"


def test_renders_and_raw_only_never_vote():
    render = qa.normalize(photo("render", "none", {"dishwasher": "present"}))
    out = _agg(render, qa.normalize(None))
    assert out["proposals"] == {} and out["photos"]["raw_only"] == 1


# --- the five sub-methods ------------------------------------------------------------------------


def test_entrants_are_registered_but_out_of_the_lab_loops():
    assert vengines.questionnaire_engines() == sorted(QA_ENGINES)
    lab = available_vision_engines()
    assert not set(QA_ENGINES) & set(lab)
    for e in ("vision_baseline_v1", "vision_ledger_v1", "vision_refuter_v1", "vision_atlas_v1"):
        assert e in lab
    assert get_vision_engine("vision_qa_listing_v1").per_listing is True


def test_single_pass_one_call_per_photo(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 2)
    fake = FakeQA()
    eng = get_vision_engine("vision_qa_single_v1")
    out = [eng.analyze_media(fake, repo, m) for m in _media(repo, lid)]
    assert len(fake.calls) == 2 and all(r["room_type"] == "unit_room:kitchen" for r in out)


def test_triage_first_asks_only_the_class_questions_with_shorter_prompts(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    m = _media(repo, lid)[0]
    eng = get_vision_engine("vision_qa_triage_v1")
    fake = FakeQA(ask={"answers": KITCHEN_DW["answers"] + [
        {"question": "elevator", "answer": "present", "cue": "", "confidence": "certain"}]})
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["triage", "ask"]
    assert "elevator" not in qa.answers_of(r) and qa.answers_of(r)["dishwasher"] == "present"
    assert fake.systems[0] == qa.TRIAGE_SYSTEM and "QUESTIONS" not in fake.systems[0]     # class call: no questions
    assert "dishwasher" in fake.systems[1] and "shared_laundry" not in fake.systems[1]    # only the kitchen's
    assert all(len(sys_) < len(qa.SYSTEM) for sys_ in fake.systems)
    render = FakeQA(photo_payload=photo("render"))
    assert eng.analyze_media(render, repo, m)["room_type"] == "render"
    assert [s for s, _ in render.calls] == ["triage"]                    # nothing to ask a render


def test_triage_first_fails_closed_when_the_question_call_fails(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)

    class NoAsk(FakeQA):
        def complete_vision(self, repo, purpose, *a, **k):
            out = super().complete_vision(repo, purpose, *a, **k)
            return None if purpose.endswith(":ask") else out

    r = get_vision_engine("vision_qa_triage_v1").analyze_media(NoAsk(), repo, _media(repo, lid)[0])
    assert r["parse_status"] == "raw_only"                                # retried, never "read, no answers"


def test_whole_listing_labels_every_image_and_checks_that_only_demote(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 3)
    eng = get_vision_engine("vision_qa_listing_v1")
    reject = {"class_ok": True, "room_ok": True,
              "verdicts": [{"question": "dishwasher", "confirmed": False, "cue": "a cabinet"}]}
    fake = FakeQA(verdict=reject)
    out = eng.analyze_media_batch(fake, repo, _media(repo, lid))
    assert fake.calls[0] == ("listing", 3) and [s for s, _ in fake.calls[1:]] == ["check"] * 3
    assert fake.labels[0] == ["PHOTO 0", "PHOTO 1", "PHOTO 2"]           # the index the model sees
    assert all(qa.answers_of(r)["dishwasher"] == "not_in_view" for r in out)
    wrong_room = FakeQA(verdict={"class_ok": False, "room_ok": True, "verdicts": []})
    out = eng.analyze_media_batch(wrong_room, repo, _media(repo, lid))
    assert all(r["room_type"] == "unclear" and r["features"] == [] for r in out)
    failed = FakeQA(verdict=None)                                        # a failed check: retried later
    out = eng.analyze_media_batch(failed, repo, _media(repo, lid))
    assert all(r["parse_status"] == "raw_only" for r in out)


def test_whole_listing_retry_still_reads_the_whole_listing(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 3)
    fake = FakeQA(verdict={"class_ok": True, "room_ok": True, "verdicts": [{"question": q, "confirmed": True, "cue": ""}
                                                          for q in qa.FILL_QUESTIONS]})
    one = [m for m in _media(repo, lid) if m["id"] == ids[2]]
    out = get_vision_engine("vision_qa_listing_v1").analyze_media_batch(fake, repo, one)
    assert fake.calls[0] == ("listing", 3)                                # all three sent as context
    assert len(out) == 1 and out[0]["media_id"] == ids[2] and out[0]["parse_status"] == "analyzed"
    assert [s for s, _ in fake.calls[1:]] == ["check"]                    # only the requested photo checked


def test_refuter_can_only_demote_and_fails_closed(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    m = _media(repo, lid)[0]
    eng = get_vision_engine("vision_qa_refute_v1")
    misfiled_laundry = photo("unit_room", "hall_or_closet", {"residential_washer_or_dryer": "present"})
    fake = FakeQA(photo_payload=misfiled_laundry, verdict={"class_ok": False, "room_ok": True, "verdicts": []})
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["propose", "refute"]
    assert r["room_type"] == "unclear" and "laundry" not in _agg(r)["proposals"]
    adder = FakeQA(verdict={"class_ok": True, "room_ok": True, "verdicts": [
        {"question": "elevator", "confirmed": True, "cue": "invented"}]})
    r = eng.analyze_media(adder, repo, m)
    assert "elevator" not in qa.answers_of(r)                             # confirming an unasked q adds nothing
    assert qa.answers_of(r)["dishwasher"] == "not_in_view"                # an unruled claim is demoted
    assert eng.analyze_media(FakeQA(verdict=None), repo, m)["parse_status"] == "raw_only"
    assert eng.analyze_media(FakeQA(verdict={"verdicts": []}), repo, m)["parse_status"] == "raw_only"
    assert eng.analyze_media(FakeQA(verdict={"class_ok": True, "verdicts": []}), repo, m)["parse_status"] == "raw_only"
    wrong_room = eng.analyze_media(FakeQA(verdict={"class_ok": True, "room_ok": False, "verdicts": []}), repo, m)
    assert wrong_room["room_type"] == "unclear" and "room not confirmed" in wrong_room["caption"]
    both = FakeQA(verdict={"class_ok": True, "room_ok": True, "verdicts": [
        {"question": "dishwasher", "confirmed": True, "cue": ""}, {"question": "dishwasher", "confirmed": False, "cue": "no"}]})
    assert qa.answers_of(eng.analyze_media(both, repo, m))["dishwasher"] == "not_in_view"   # yes AND no is not yes


@pytest.mark.parametrize("verdict", [
    {"class_ok": True, "room_ok": True, "verdicts": [{"question": q, "confirmed": True, "cue": ""} for q in qa.QUESTION_ORDER]},
    {"class_ok": True, "room_ok": True, "verdicts": [{"question": q, "confirmed": False, "cue": ""} for q in qa.QUESTION_ORDER]},
    {"class_ok": True, "room_ok": True, "verdicts": []},
    {"class_ok": False, "room_ok": True, "verdicts": [{"question": "dishwasher", "confirmed": True, "cue": ""}]},
    {"class_ok": True, "room_ok": False, "verdicts": [{"question": "dishwasher", "confirmed": True, "cue": ""}]},
    {"class_ok": True, "room_ok": True, "verdicts": [{"question": "elevator", "confirmed": True, "cue": ""}],
     "answers": [{"question": "elevator", "answer": "present"}], "photo_class": "common_area"},
    {"class_ok": "yes", "room_ok": True, "verdicts": []},
    {"class_ok": True, "verdicts": []},
    None,
])
@pytest.mark.parametrize("first", [
    KITCHEN_DW,
    # a first pass that leaves applicable fill questions UNANSWERED: a verifier confirming them must add nothing
    photo("unit_room", "studio_main", {"dishwasher": "present"}),
    photo("unit_room", "kitchen", {"room_in_full": "most_of_room"}),
    photo("unit_room", "bedroom", {"room_in_full": "most_of_room", "bedroom_window": "absent",
                                   "residential_washer_or_dryer": "not_in_view"}),
    SHARED_LAUNDRY,
])
def test_a_verifier_never_adds_or_upgrades(first, verdict):
    from nest.vision.qa_engines import _apply_verdicts
    before = qa.normalize(first, 9)
    after = _apply_verdicts(before, verdict, 9, "check")
    if after["parse_status"] == "raw_only":
        return                                                           # failed: retried, nothing kept
    if after["room_type"] != before["room_type"]:
        if after["room_type"] == "unclear":
            assert after["features"] == []
            return
        assert after["room_type"] == "common_area:other_common"          # a kind may only drop to "unknown kind"
        assert before["room_type"].startswith("common_area:")
    b, a = qa.answers_of(before), qa.answers_of(after)
    assert set(a) <= set(b)                                              # nothing added
    for q, v in a.items():
        assert v == b[q] or v == "not_in_view"                           # unchanged or demoted


def test_ledger_reuse_settles_only_what_the_text_states(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    m = _media(repo, lid)[0]
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "kitchen", "caption": "a kitchen with a dishwasher and a stacked washer",
        "features": [{"name": "dishwasher", "value": "stainless dishwasher", "basis": "observed",
                      "confidence": 0.9, "cue": "left of the sink"}], "red_flags": [], "parse_status": "analyzed"})
    conn.close()
    eng = get_vision_engine("vision_qa_ledger_v1")
    shared = photo("common_area", "laundry_room", {"shared_laundry": "present", "elevator": "present"})
    fake = FakeQA(text=json.dumps(shared))
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["text"]                        # every question was a stated presence
    assert qa.answers_of(r) == {"shared_laundry": "present", "elevator": "present"}
    assert all(f["cue"].startswith("from the Ledger evidence") and f["basis"] == "inferred" for f in r["features"])
    assert "read from the Ledger evidence, not the photo" in r["caption"]   # disclosed as text-only
    # a judgment (room_in_full) is never settled by text, even when every presence is
    all_present = photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present",
                                                 "residential_washer_or_dryer": "present"})
    fake = FakeQA(text=json.dumps(all_present))
    fake.photo_payload = {"answers": [{"question": "room_in_full", "answer": "part_of_room", "cue": "px",
                                       "confidence": "probable"}]}
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["text", "vision"] and qa.answers_of(r)["room_in_full"] == "part_of_room"
    assert "not the photo" not in r["caption"]
    # "not in view" from a reader that never saw the photo settles nothing: the photo is asked
    partly = photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present",
                                            "residential_washer_or_dryer": "not_in_view"})
    fake = FakeQA(text="```json\n" + json.dumps(partly) + "\n```")
    fake.photo_payload = {"answers": [{"question": "residential_washer_or_dryer", "answer": "not_in_view",
                                       "cue": "pixels", "confidence": "probable"},
                                      {"question": "room_in_full", "answer": "part_of_room", "cue": "pixels",
                                       "confidence": "probable"}]}
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["text", "vision"]
    assert "residential_washer_or_dryer" in fake.users[-1] and "dishwasher" not in fake.users[-1]
    got = qa.answers_of(r)
    assert got["dishwasher"] == "present" and got["residential_washer_or_dryer"] == "not_in_view"
    assert got["room_in_full"] == "part_of_room"                         # asked of the photo, not the text
    by = {f["name"]: f for f in r["features"]}
    assert by["dishwasher"]["basis"] == "inferred" and by["residential_washer_or_dryer"]["basis"] == "observed"


def test_ledger_reuse_without_a_ledger_row_reads_the_photo(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    fake = FakeQA()
    get_vision_engine("vision_qa_ledger_v1").analyze_media(fake, repo, _media(repo, lid)[0])
    assert [s for s, _ in fake.calls] == ["vision"]


def test_ledger_reuse_degrades_without_a_key(repo, tmp_path):
    from nest.vision.provider import NullVisionProvider
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "kitchen", "caption": "k", "features": [], "red_flags": [], "parse_status": "analyzed"})
    conn.close()
    eng = get_vision_engine("vision_qa_ledger_v1")
    assert eng.analyze_media(NullVisionProvider(), repo, _media(repo, lid)[0])["parse_status"] == "raw_only"

    class VisionOnly:                                                    # an older provider with no text call
        def complete_vision(self, *a, **k):
            return None

    assert eng.analyze_media(VisionOnly(), repo, _media(repo, lid)[0])["parse_status"] == "raw_only"


def test_the_provider_sends_each_label_right_before_its_image(repo, monkeypatch, tmp_path):
    from nest.vision import provider as vprovider
    sent = {}

    class FakeResp:
        class _c:
            class message:
                content = "{}"
        choices = [_c]
        usage = None

    class FakeClient:
        def __init__(self, api_key=None, **kwargs):
            pass

        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    sent["content"] = kw["messages"][-1]["content"]
                    return FakeResp

    import openai
    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    repo.set_setting("secret_openai_api_key", "sk-test")
    imgs = []
    for i in range(2):
        p = tmp_path / ("i%d.webp" % i)
        p.write_bytes(b"x%d" % i)
        imgs.append(str(p))
    prov = vprovider.OpenAIVisionProvider(repo.get_settings())
    prov.complete_vision(repo, "vision:t", imgs, "s", "u", image_labels=["PHOTO 0", "PHOTO 1"])
    kinds = [(c["type"], c.get("text")) for c in sent["content"]]
    assert kinds == [("text", "u"), ("text", "PHOTO 0"), ("image_url", None), ("text", "PHOTO 1"), ("image_url", None)]
    prov.complete_vision(repo, "vision:t", imgs, "s", "u")               # no labels: unchanged layout
    assert [c["type"] for c in sent["content"]] == ["text", "image_url", "image_url"]


def test_analyze_listing_rolls_up_proposals_and_caches(repo, tmp_path, monkeypatch):
    lid, ids = _listing_with_photos(repo, tmp_path, 2)
    fake = FakeQA()
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: fake)
    out = analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    assert out["calls_made"] == 2 and out["profile"]["proposals"]["dishwasher"]["value"] is True
    conn = db.connect()
    rows = conn.execute("SELECT engine, room_type FROM media_vision WHERE listing_id=?", (lid,)).fetchall()
    conn.close()
    assert {(r["engine"], r["room_type"]) for r in rows} == {("vision_qa_single_v1", "unit_room:kitchen")}
    again = analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    assert again["calls_made"] == 0 and again["cached"] == 2
    attrs = repo.get_listing(lid).attributes
    assert "dishwasher" not in attrs                                     # nothing writes a field (yet)


def test_a_failed_read_does_not_poison_the_retry(repo, tmp_path, monkeypatch):
    """Pre-G20 bug: write_vision returned the stale raw_only row, so a successful retry was never
    stored and the photo stayed unreadable forever."""
    lid, _ = _listing_with_photos(repo, tmp_path, 1)

    class Broken(FakeQA):
        def complete_vision(self, *a, **k):
            self.calls.append(("x", 1))
            return None

    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: Broken())
    first = analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    assert first["per_image"][0]["parse_status"] == "raw_only"
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: FakeQA())
    retry = analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    assert retry["calls_made"] == 1 and retry["per_image"][0]["parse_status"] == "analyzed"
    third = analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    assert third["calls_made"] == 0                                      # now a real cache hit


def test_g10_engines_keep_their_rollup(repo, tmp_path, monkeypatch):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)

    class Ledgerish(FakeQA):
        def complete_vision(self, *a, **k):
            return {"room_type": "kitchen", "caption": "c", "features": [], "red_flags": [],
                    "appeal": {"score": 50, "confidence": 0.5, "cues": []}}

    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: Ledgerish())
    out = analyze_listing(repo, lid, engine_name="vision_baseline_v1", model="gpt-5-mini")
    assert "rooms_covered" in out["profile"] and "proposals" not in out["profile"]


def test_running_an_entrant_changes_no_score(repo, tmp_path, monkeypatch):
    for p in default_preferences():
        repo.upsert_preference(p)
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    eng = get_engine("weighted_rule_v0")
    prefs, settings = repo.list_preferences(active_only=True), repo.get_settings()
    before = eng.score(repo.get_listing(lid), prefs, settings)
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: FakeQA())
    for e in QA_ENGINES:
        analyze_listing(repo, lid, engine_name=e, model="gpt-5-mini")
    after = eng.score(repo.get_listing(lid), prefs, settings)
    assert after.total == before.total and after.metrics == before.metrics


# --- the tournament scorer -------------------------------------------------------------------------


def test_score_gold_counts_false_presence_and_unsupported_absence():
    gold = {1: {"photo_class": "common_area", "room": "laundry_room",
                "answers": {"shared_laundry": "present", "elevator": "not_in_view"}},
            2: {"photo_class": "unit_room", "room": "kitchen",
                "answers": {"room_in_full": "part_of_room", "dishwasher": "not_in_view",
                            "residential_washer_or_dryer": "not_in_view"}}}
    results = {1: res("unit_room", "hall_or_closet", {"residential_washer_or_dryer": "present"}, 1),   # the §1 failure
               2: res("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "absent"}, 2)}
    s = qa_eval.score_gold(gold, results, focus={1})
    assert s["read"] == 2 and s["class_accuracy"] == 0.5 and s["focus_class_ok"] == "0 of 1"
    assert s["present_precision"] == 0.0 and s["false_present"][0]["question"] == "residential_washer_or_dryer"
    assert s["present_recall"] == 0.0 and s["unsupported_absent"] == 1
    gold[2]["skip"] = {"dishwasher", "room_in_full"}                    # a disputed answer is not scored
    s = qa_eval.score_gold(gold, results)
    assert s["unsupported_absent"] == 0 and s["answer_accuracy"] == 0.0     # 3 scored answers, none matched


def test_score_listings_and_cost(repo, tmp_path, monkeypatch):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE id=?", (lid,)).fetchone()[0] or "{}")
    attrs["dishwasher"] = True
    conn.execute("UPDATE listings SET attributes=? WHERE id=?", (json.dumps(attrs), lid))
    conn.commit()
    conn.close()
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: FakeQA())
    analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    from nest.costs import record_usage
    record_usage(repo, provider="openai", step="vision-analyze", model="gpt-5-mini", tokens_in=1000,
                 tokens_out=100, images=1, purpose="vision:vision_qa_single_v1", listing_id=lid)
    conn = db.connect()
    try:
        lv = qa_eval.score_listings(conn, "vision_qa_single_v1", [lid])
        cost = qa_eval.engine_cost(conn, "vision_qa_single_v1")
        other = qa_eval.engine_cost(conn, "vision_qa_triage_v1")
    finally:
        conn.close()
    f = lv["fields"]["dishwasher"]
    assert f["fill"] == 1 and f["fill_agree"] == 1 and f["fill_overlap"] == 1 and f["fill_on_unknown"] == 0
    assert cost["calls"] == 1 and other["calls"] == 0
    conn = db.connect()
    try:                                                                 # the bill is this model's, these listings'
        assert qa_eval.engine_cost(conn, "vision_qa_single_v1", model="gpt-5")["calls"] == 0
        assert qa_eval.engine_cost(conn, "vision_qa_single_v1", listing_ids=[lid + 999])["calls"] == 0
        assert qa_eval.latest_results(conn, "vision_qa_single_v1", model="gpt-5") == {}
        cov = qa_eval.pilot_coverage(conn, qa_eval.latest_results(conn, "vision_qa_single_v1"), [lid])
        assert cov == {"photos": 1, "analyzed": 1, "raw_only": 0, "text_only": 0}
    finally:
        conn.close()


def test_tournament_script_refuses_the_live_data_dir(tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "g20_tournament", Path(__file__).resolve().parents[1] / "scripts" / "g20_tournament.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with pytest.raises(SystemExit):
        mod._refuse_live(tmp_path / "data" / "nest.db")
    mod._refuse_live(tmp_path / "data_test" / "g20" / "pilot.db")       # a scratch copy is fine


def test_laundry_in_building_beside_a_known_in_unit_is_compatible(repo, tmp_path, monkeypatch):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    conn.execute("UPDATE listings SET laundry='in_unit' WHERE id=?", (lid,))
    conn.commit()
    conn.close()
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: FakeQA(photo_payload=SHARED_LAUNDRY))
    analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    conn = db.connect()
    try:
        f = qa_eval.score_listings(conn, "vision_qa_single_v1", [lid])["fields"]["laundry"]
    finally:
        conn.close()
    assert f["fill_agree"] == 1 and f["disagree"] == []                  # a building can have both


def test_a_room_disputed_gold_photo_scores_only_what_both_labellers_answered():
    gold = {5: {"photo_class": "unit_room", "room": "living_room", "room_disputed": True,
                "answers": {"room_in_full": "most_of_room", "windows": "2"}, "skip": {"bedroom_window"}}}
    as_bedroom = {5: res("unit_room", "bedroom", {"room_in_full": "most_of_room", "windows": "2",
                                                  "bedroom_window": "present", "residential_washer_or_dryer": "absent"}, 5)}
    s = qa_eval.score_gold(gold, as_bedroom)
    assert s["present_answers"] == 0 and s["unsupported_absent"] == 0 and s["answer_accuracy"] == 1.0


def test_the_table_shows_coverage_and_keeps_fills_and_holds_apart():
    row = {"engine": "e", "coverage": {"photos": 10, "analyzed": 7, "raw_only": 3, "text_only": 0},
           "gold": {"read": 3, "photos": 4, "class_accuracy": 1.0, "class_ok": 3, "focus_class_ok": "1 of 1",
                    "present_precision": 0.5, "present_ok": 1, "present_answers": 2, "present_recall": 1.0,
                    "present_found": 1, "gold_present": 1, "unsupported_absent": 0, "answer_accuracy": 0.9,
                    "answers_ok": 9, "answers_scored": 10},
           "listings": {"fields": {"dishwasher": {"fill": 1, "hold": 2, "conflicts": 0}}},
           "cost": {"calls": 9, "usd": 0.04}, "fills": 1, "fills_on_unknown": 1, "fills_agree": "0 of 0",
           "holds": 2, "holds_agree": "1 of 2", "conflicts": 0, "usd_per_listing": 0.002}
    md = qa_eval.render_markdown([row])
    assert "| 7/10 | 3/4 (incomplete) |" in md and "0.5 (1/2)" in md and "0.9 (9/10)" in md
    assert "| 1 (1) | 0 of 0 | 2 (1 of 2) |" in md
    assert "| e | 1 / 2 / 0 |" in md


def _runner():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "g20_tournament", Path(__file__).resolve().parents[1] / "scripts" / "g20_tournament.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_runner_refuses_an_unknown_entrant_or_model():
    import argparse
    mod = _runner()
    with pytest.raises(SystemExit):                                      # a typo would have run the baseline
        mod._check(argparse.Namespace(engines=["vision_qa_singel_v1"], model="gpt-5-mini"))
    with pytest.raises(SystemExit):
        mod._check(argparse.Namespace(engines=None, model="gpt-6"))
    mod._check(argparse.Namespace(engines=list(QA_ENGINES), model="gpt-5"))


def test_prepare_copies_through_a_path_with_a_hash(repo, tmp_path):
    import argparse
    import sqlite3
    from nest import config
    mod = _runner()
    src = tmp_path / "src #1" / "nest.db"
    src.parent.mkdir()
    repo.add_listing(Listing(address="X", rent=1))
    live, con = sqlite3.connect(str(config.DB_PATH)), sqlite3.connect(str(src))
    live.backup(con)
    live.close()
    con.close()
    out = tmp_path / "copy #2.db"
    mod.cmd_prepare(argparse.Namespace(source=str(src), db=str(out)))
    check = sqlite3.connect(str(out))
    try:
        assert check.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 1
    finally:
        check.close()
    assert not (tmp_path / "src ").exists()                              # no stray truncated-path file
    with pytest.raises(SystemExit):                                      # a source with no listings: nothing kept
        empty = tmp_path / "empty.db"
        sqlite3.connect(str(empty)).execute("CREATE TABLE listings (id INTEGER)").connection.close()
        mod.cmd_prepare(argparse.Namespace(source=str(empty), db=str(tmp_path / "copy3.db")))
    assert not (tmp_path / "copy3.db").exists()


# --- review round 2: the residuals and the new findings ------------------------------------------------


def test_whole_listing_maps_each_index_to_its_own_photo(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 3)

    class Shuffled(FakeQA):
        def complete_vision(self, repo, purpose, image_paths, *a, **k):
            super().complete_vision(repo, purpose, image_paths, *a, **k)
            if purpose.endswith(":listing"):          # out of order, each index a different room
                rooms = {0: "kitchen", 1: "bathroom", 2: "bedroom"}
                return {"photos": [dict(photo("unit_room", rooms[i], {"room_in_full": "part_of_room"}), photo_index=i)
                                   for i in (2, 0, 1)]}
            return {"class_ok": True, "room_ok": True, "verdicts": []}

    out = get_vision_engine("vision_qa_listing_v1").analyze_media_batch(Shuffled(), repo, _media(repo, lid))
    assert [r["room_type"] for r in out] == ["unit_room:kitchen", "unit_room:bathroom", "unit_room:bedroom"]


@pytest.mark.parametrize("indices", [(1, 2, 3), (0, 1), (0, 0, 1, 2), (0, 1, 7)])
def test_whole_listing_refuses_a_shifted_partial_or_duplicated_index_set(repo, tmp_path, indices):
    lid, ids = _listing_with_photos(repo, tmp_path, 3)

    class Bad(FakeQA):
        def complete_vision(self, repo, purpose, image_paths, *a, **k):
            super().complete_vision(repo, purpose, image_paths, *a, **k)
            if purpose.endswith(":listing"):
                return {"photos": [dict(KITCHEN_DW, photo_index=i) for i in indices]}
            return {"class_ok": True, "room_ok": True, "verdicts": []}

    out = get_vision_engine("vision_qa_listing_v1").analyze_media_batch(Bad(), repo, _media(repo, lid))
    assert all(r["parse_status"] == "raw_only" for r in out)            # never mis-attributed: retried


def test_ledger_reuse_survives_a_sloppy_text_reply(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "exterior", "caption": "a facade", "features": [], "red_flags": [], "parse_status": "analyzed"})
    conn.close()
    eng, m = get_vision_engine("vision_qa_ledger_v1"), _media(repo, lid)[0]
    for text in ('{"photo_class": "exterior", "answers": "none"}',            # no room key, answers not a list
                 '{"photo_class": "unit_room", "answers": []}',               # a unit room with no room: unsettled
                 'not json at all'):
        fake = FakeQA(text=text)
        r = eng.analyze_media(fake, repo, m)                                  # no KeyError / TypeError
        assert r["parse_status"] in ("analyzed", "raw_only")


def test_ledger_reuse_does_not_settle_a_self_contradicting_text_reading(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "kitchen", "caption": "k", "features": [], "red_flags": [], "parse_status": "analyzed"})
    conn.close()
    text = photo("unit_room", "kitchen", {"dishwasher": "present"})
    text["answers"].append({"question": "dishwasher", "answer": "absent", "cue": "", "confidence": "guess"})
    fake = FakeQA(text=json.dumps(text))
    fake.photo_payload = {"answers": [{"question": "dishwasher", "answer": "not_in_view", "cue": "px",
                                       "confidence": "probable"}]}
    r = get_vision_engine("vision_qa_ledger_v1").analyze_media(fake, repo, _media(repo, lid)[0])
    assert "dishwasher" in fake.users[-1]                                 # asked of the photo, not settled
    assert qa.answers_of(r)["dishwasher"] == "not_in_view"
    empty_cue = photo("common_area", "laundry_room", {"shared_laundry": "present", "elevator": "present"})
    for a in empty_cue["answers"]:
        a["cue"] = ""
    r = get_vision_engine("vision_qa_ledger_v1").analyze_media(FakeQA(text=json.dumps(empty_cue)), repo,
                                                                _media(repo, lid)[0])
    assert all(f["basis"] == "inferred" for f in r["features"])         # text is never "observed"


def test_ledger_reuse_fails_closed_when_its_photo_call_fails(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "kitchen", "caption": "k", "features": [], "red_flags": [], "parse_status": "analyzed"})
    conn.close()

    class NoPhoto(FakeQA):
        def complete_vision(self, *a, **k):
            super().complete_vision(*a, **k)
            return None

    r = get_vision_engine("vision_qa_ledger_v1").analyze_media(
        NoPhoto(text=json.dumps(photo("unit_room", "kitchen", {"dishwasher": "present"}))), repo, _media(repo, lid)[0])
    assert r["parse_status"] == "raw_only"


def test_light_surroundings_cannot_carry_or_flip_the_dim_side_either():
    moderate = res("unit_room", "living_room", {"natural_light": "moderate"}, 1)
    walls = [res("window_view", "", {"outlook": "wall_close"}, 10 + i) for i in range(8)]
    assert "good_light" not in _agg(moderate, *walls)["proposals"]       # eight walls cannot carry "dim"
    dim = res("unit_room", "bedroom", {"natural_light": "dim"}, 2)
    skies = [res("window_view", "", {"outlook": "open_sky"}, 20 + i) for i in range(5)]
    assert "good_light" not in _agg(dim, *skies)["proposals"]            # ...nor lift a dim unit
    p = _agg(dim, res("unit_room", "living_room", {"natural_light": "bright"}, 3),            # (-3 + 1) / 4
             res("unit_room", "living_room", {"natural_light": "dim"}, 4),
             res("unit_room", "bedroom", {"natural_light": "dim"}, 6))["proposals"]["good_light"]
    assert p["value"] is False and p["media_ids"] == [2, 4, 6] and p["dissent"][0]["media_id"] == 3


def test_an_upper_floor_alone_settles_the_ground_floor_question():
    high = res("window_view", "", {"unit_floor": "high", "street": "busy_avenue"}, 1)
    rear = res("exterior", "", {"unit_floor": "unclear", "street": "courtyard_or_rear"}, 2)
    p = _agg(high, rear)["proposals"]["ground_floor_busy_street"]
    assert p["value"] is False and p["media_ids"] == [1]                 # a street dispute cannot undo it
    one = res("exterior", "", {"unit_floor": "ground", "street": "busy_avenue"}, 5)
    assert _agg(one)["proposals"]["ground_floor_busy_street"]["media_ids"] == [5]   # cited once


def test_get_cached_prefers_an_analyzed_reading_over_a_failed_placeholder(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    try:
        vstore.write_vision(conn, ids[0], lid, "vision_qa_single_v1", "gpt-5-mini", "host-a", qa.normalize(KITCHEN_DW))
        vstore.write_vision(conn, ids[0], lid, "vision_qa_single_v1", "gpt-5-mini", "host-b", qa.normalize(None))
        got = vstore.get_cached(conn, ids[0], "vision_qa_single_v1", "gpt-5-mini", "host-b")
    finally:
        conn.close()
    assert got["parse_status"] == "analyzed"                             # never re-billed for host-b


def test_replacing_a_failed_placeholder_records_the_failure(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    try:
        vstore.write_vision(conn, ids[0], lid, "vision_qa_single_v1", "gpt-5-mini", "h", qa.normalize(None))
        vstore.write_vision(conn, ids[0], lid, "vision_qa_single_v1", "gpt-5-mini", "h", qa.normalize(KITCHEN_DW))
    finally:
        conn.close()
    events = [d for d in repo.list_decisions() if d.event_type == "vision_retry_replaced"]
    assert len(events) == 1 and events[0].payload["media_id"] == ids[0]


def test_the_mine_stops_when_only_failures_are_retried(repo, monkeypatch, tmp_path):
    _listing_with_photos(repo, tmp_path, 1)
    passes = {"n": 0}

    def failing(_repo, lid, **kw):
        passes["n"] += 1
        assert passes["n"] < 10, "the mine kept retrying a photo that always fails"
        return {"calls_made": 1, "fresh_analyzed": 0}

    monkeypatch.setattr(vengines, "analyze_listing", failing)
    vengines.mine_library(repo, "vision_ledger_v1", "gpt-5-mini", k=8)
    assert passes["n"] == 1


def test_nothing_is_logged_when_nothing_leaves_the_machine(repo):
    from nest.vision import provider as vprovider
    prov = vprovider.OpenAIVisionProvider({})                            # no key anywhere
    assert prov.complete_vision(repo, "vision:t", ["x.webp"], "s", "u") is None
    assert prov.complete_text(repo, "vision:t", "s", "u") is None
    assert [d for d in repo.list_decisions() if d.event_type == "outbound_vision"] == []


def test_atlas_sends_the_indices_its_prompt_promises(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 2)
    seen = {}

    class Rec(FakeQA):
        def complete_vision(self, repo, purpose, image_paths, system, user_text, schema=None, listing_id=None,
                            media_id=None, image_labels=None):
            if purpose.endswith(":council"):
                seen["labels"] = image_labels
            return None

        def complete_text(self, *a, **k):
            return None

    get_vision_engine("vision_atlas_v1").analyze_media_batch(Rec(), repo, _media(repo, lid))
    assert seen["labels"] == ["PHOTO 0", "PHOTO 1"]


def test_the_scorer_counts_held_proposals_against_known_values(repo, tmp_path, monkeypatch):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE id=?", (lid,)).fetchone()[0] or "{}")
    attrs["has_bedroom_window"] = False
    conn.execute("UPDATE listings SET attributes=? WHERE id=?", (json.dumps(attrs), lid))
    conn.commit()
    conn.close()
    gone = photo("unit_room", "bedroom", {"room_in_full": "most_of_room", "bedroom_window": "absent"})
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: FakeQA(photo_payload=gone))
    analyze_listing(repo, lid, engine_name="vision_qa_single_v1", model="gpt-5-mini")
    conn = db.connect()
    try:
        f = qa_eval.score_listings(conn, "vision_qa_single_v1", [lid])["fields"]["has_bedroom_window"]
        rows = qa_eval.tournament_table(conn, ["vision_qa_single_v1"], {}, [lid], model="gpt-5",
                                        versions={"vision_qa_single_v1": "3"})
        old = qa_eval.tournament_table(conn, ["vision_qa_single_v1"], {}, [lid], versions={"vision_qa_single_v1": "1"})
    finally:
        conn.close()
    assert f["hold"] == 1 and f["hold_agree"] == 1 and f["fill"] == 0
    assert rows[0]["coverage"]["analyzed"] == 0                          # another model's rows are not scored
    assert old[0]["coverage"]["analyzed"] == 0                           # nor an older entrant version's


def test_gold_lines_that_skip_the_room_are_room_disputed(tmp_path):
    f = tmp_path / "gold.jsonl"
    f.write_text(json.dumps({"media_id": 1, "photo_class": "unit_room", "room": "bedroom",
                             "answers": {"windows": "2"}, "skip": ["room", "outlook"]}) + "\n", encoding="utf-8")
    g = qa_eval.load_gold(f)[1]
    assert g["room_disputed"] is True and g["skip"] == {"outlook"}


def test_the_runner_refuses_missing_inputs_and_stale_readings(repo, tmp_path, monkeypatch):
    import argparse
    from nest import config
    mod = _runner()
    with pytest.raises(SystemExit):
        mod._require_db(tmp_path / "nope.db")
    with pytest.raises(SystemExit):
        mod.cmd_report(argparse.Namespace(db=str(config.DB_PATH), pilot="p", engines=None, model="gpt-5-mini",
                                          gold=str(tmp_path / "missing.jsonl"), focus=None, out=None))
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_qa_single_v1", "gpt-5-mini", "h", qa.normalize(KITCHEN_DW),
                        engine_version="1")
    try:
        assert mod._stale_versions(conn, ["vision_qa_single_v1", "vision_qa_triage_v1"]) == {"vision_qa_single_v1": 1}
    finally:
        conn.close()


def test_the_estimate_prices_the_whole_gallery_for_the_listing_entrant(repo, tmp_path):
    from nest import config
    mod = _runner()
    lid, ids = _listing_with_photos(repo, tmp_path, 4)
    conn = db.connect()
    for mid in ids[:3]:                                                  # three of four already read
        vstore.write_vision(conn, mid, lid, "vision_qa_listing_v1", "gpt-5-mini",
                            vengines._image_hash({"id": mid, "local_path": None, "source_url": "http://x/p%d.webp" % (mid - ids[0])}),
                            qa.normalize(KITCHEN_DW, mid), engine_version="3")
    conn.close()
    with db.pinned(config.DB_PATH):
        rows, total, per_call, _ = mod._plan(["vision_qa_listing_v1", "vision_qa_single_v1"], [lid], "gpt-5-mini")
    listing_row = rows[0]
    assert listing_row[2] >= 1                                           # at least the unread photo is to read
    assert listing_row[3] == pytest.approx((4 + listing_row[2] * mod.LISTING_CHECKS_PER_PHOTO) * per_call)


# --- review round 3: the last residuals ------------------------------------------------------------------


def test_the_text_only_mark_survives_a_long_summary(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "other", "caption": "a render", "features": [], "red_flags": [], "parse_status": "analyzed"})
    conn.close()
    long_render = dict(photo("render"), summary="a computer-generated living room " * 12)   # ~400 chars
    r = get_vision_engine("vision_qa_ledger_v1").analyze_media(FakeQA(text=json.dumps(long_render)), repo,
                                                                _media(repo, lid)[0])
    assert r["caption"].endswith("read from the Ledger evidence, not the photo") and len(r["caption"]) <= 300
    conn = db.connect()
    try:
        cov = qa_eval.pilot_coverage(conn, {ids[0]: r}, [lid])
    finally:
        conn.close()
    assert cov["text_only"] == 1


def test_an_unconfirmed_common_area_kind_keeps_the_answers():
    from nest.vision.qa_engines import _apply_verdicts
    before = qa.normalize(SHARED_LAUNDRY, 7)
    after = _apply_verdicts(before, {"class_ok": True, "room_ok": False, "verdicts": [
        {"question": "shared_laundry", "confirmed": True, "cue": ""}]}, 7, "check")
    assert after["room_type"] == "common_area:other_common"              # the kind decides no question
    assert qa.answers_of(after)["shared_laundry"] == "present"
    unit = _apply_verdicts(qa.normalize(KITCHEN_DW, 8), {"class_ok": True, "room_ok": False, "verdicts": []}, 8, "check")
    assert unit["room_type"] == "unclear"                                # a unit room does decide them


def test_living_areas_that_disagree_on_light_are_a_visible_conflict():
    bright = res("unit_room", "living_room", {"natural_light": "bright"}, 1)
    dim = res("unit_room", "bedroom", {"natural_light": "dim"}, 2)
    out = _agg(bright, dim)
    assert "good_light" not in out["proposals"]
    assert out["conflicts"]["good_light"] == {"reason": "living areas disagree on light", "media_ids": [1, 2]}


def test_atlas_stores_an_unread_photo_as_raw_only_without_a_caption_call(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 2)

    class Failed(FakeQA):
        def complete_vision(self, *a, **k):
            self.calls.append(("vision", 0))
            return None

        def complete_text(self, *a, **k):
            self.calls.append(("caption", 0))
            return "a caption nobody earned"

    fake = Failed()
    out = get_vision_engine("vision_atlas_v1").analyze_media_batch(fake, repo, _media(repo, lid))
    assert all(r["parse_status"] == "raw_only" for r in out)
    assert ("caption", 0) not in fake.calls                              # nothing billed for an unread photo


# --- review round 4: fairness and bookkeeping before the paid pilot ---------------------------------------


def test_a_room_only_demotion_is_not_a_class_miss_and_its_note_survives():
    from nest.vision.qa_engines import _apply_verdicts
    long_studio = dict(photo("unit_room", "studio_main", {"room_in_full": "most_of_room",
                                                          "residential_washer_or_dryer": "present"}),
                       summary="a long description of a sunny studio main room " * 8)        # ~400 chars
    after = _apply_verdicts(qa.normalize(long_studio, 3), {"class_ok": True, "room_ok": False, "verdicts": [
        {"question": "residential_washer_or_dryer", "confirmed": True, "cue": ""}]}, 3, "refuter")
    assert after["room_type"] == "unclear" and after["caption"].endswith("refuter: room not confirmed")
    gold = {3: {"photo_class": "unit_room", "room": "living_room", "answers": {"room_in_full": "most_of_room"}}}
    s = qa_eval.score_gold(gold, {3: after})
    assert s["class_accuracy"] == 1.0                                    # the class was right
    assert s["answer_accuracy"] == 0.0                                   # the dropped answers still cost
    wrong_class = _apply_verdicts(qa.normalize(long_studio, 4), {"class_ok": False, "room_ok": True, "verdicts": []},
                                  4, "refuter")
    assert qa_eval.score_gold({4: gold[3]}, {4: wrong_class})["class_accuracy"] == 0.0


def test_the_cost_column_shows_sent_attempts_beside_billed_calls(repo, tmp_path):
    from nest.costs import record_usage
    from nest.models import DecisionLog
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    for _ in range(3):                                                   # three sent...
        repo.log_decision(DecisionLog(event_type="outbound_vision", summary="s", listing_id=lid,
                                      payload={"purpose": "vision:vision_qa_single_v1", "model": "gpt-5-mini"}))
    record_usage(repo, provider="openai", step="vision-analyze", model="gpt-5-mini", tokens_in=10, tokens_out=1,
                 images=1, purpose="vision:vision_qa_single_v1", listing_id=lid)      # ...one came back billed
    conn = db.connect()
    try:
        cost = qa_eval.engine_cost(conn, "vision_qa_single_v1", model="gpt-5-mini")
    finally:
        conn.close()
    assert cost["calls"] == 1 and cost["attempts"] == 3


def test_ctrl_c_finishes_the_photo_in_flight(monkeypatch):
    import threading as real_threading
    mod = _runner()
    seen = {}

    class OneInterrupt:
        def __init__(self, target, args=(), daemon=None):
            self.target, self.args, self.alive, self.joins = target, args, True, 0

        def start(self):
            pass

        def is_alive(self):
            return self.alive

        def join(self, timeout=None):
            self.joins += 1
            if self.joins == 1:
                raise KeyboardInterrupt                                  # the operator presses Ctrl+C
            self.target(*self.args)
            self.alive = False

    def analyze(repo, lid, engine_name=None, model=None, prefilter_k=None, cancel=None):
        seen["cancel_set"] = cancel.is_set()                             # the call in flight sees the stop
        return {"calls_made": 1}

    monkeypatch.setattr(mod.threading, "Thread", OneInterrupt)
    ev = real_threading.Event()
    out = mod._analyze_interruptibly(analyze, None, 1, "vision_qa_single_v1", "gpt-5-mini", ev)
    assert out == {"calls_made": 1} and ev.is_set() and seen["cancel_set"]


def test_the_interruptible_worker_reads_the_pinned_database(tmp_path):
    """v2 pilot regression ($0): the worker thread lost db.pinned() (a ContextVar) and read nothing."""
    import threading
    mod = _runner()
    target = tmp_path / "pinned.db"
    seen = {}

    def analyze(repo, lid, engine_name=None, model=None, prefilter_k=None, cancel=None):
        seen["path"] = db.active_path()
        return {"calls_made": 0}

    with db.pinned(target):
        mod._analyze_interruptibly(analyze, None, 1, "vision_qa_single_v1", "gpt-5-mini", threading.Event())
    assert seen["path"] == target
