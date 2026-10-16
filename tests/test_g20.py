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

    def available(self, settings=None):
        return True

    def complete_vision(self, repo, purpose, image_paths, system, user_text, schema=None,
                        listing_id=None, media_id=None):
        step = purpose.split(":")[2] if purpose.count(":") >= 2 else ""
        self.calls.append((step, len(image_paths or [])))
        if step in ("check", "refute"):
            return self.verdict
        if step == "triage":
            return self.triage or {k: self.photo_payload[k] for k in ("photo_class", "room", "summary")}
        if step == "ask":
            return self.ask or {"answers": self.photo_payload["answers"]}
        if step == "listing":
            return {"photos": [dict(self.photo_payload, photo_index=i) for i in range(len(image_paths))]}
        return json.loads(json.dumps(self.photo_payload))

    def complete_text(self, repo, purpose, system, user_text, listing_id=None, media_id=None):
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
        {"question": "dishwasher", "answer": "absent", "cue": "", "confidence": "certain"},     # duplicate
        {"question": "residential_washer_or_dryer", "answer": "maybe", "cue": "", "confidence": "x"},  # off-enum
    ]
    r = qa.normalize(raw, 7)
    assert r["parse_status"] == "analyzed" and r["room_type"] == "unit_room:kitchen"
    assert qa.answers_of(r) == {"room_in_full": "most_of_room", "dishwasher": "present"}
    assert all(f["basis"] == "observed" for f in r["features"])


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
    assert qa.normalize(photo("spaceship"))["room_type"] == "unclear"
    assert qa.normalize(photo("common_area", "sauna"))["room_type"] == "common_area:other_common"
    bad_room = qa.normalize(photo("unit_room", "garage", {"dishwasher": "present", "room_in_full": "unclear"}))
    assert bad_room["room_type"] == "unit_room"
    assert "dishwasher" not in qa.answers_of(bad_room)                 # a kitchen question needs a kitchen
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
    assert misfiled["room_type"] == "unit_room"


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


def test_ground_floor_busy_street_is_always_held():
    ground_busy = res("exterior", "", {"unit_floor": "ground", "street": "busy_avenue"}, 1)
    high = res("window_view", "", {"unit_floor": "high", "street": "unclear", "outlook": "open_sky"}, 2)
    p = _agg(ground_busy)["proposals"]["ground_floor_busy_street"]
    assert p["value"] is True and p["state"] == "hold"
    assert _agg(high)["proposals"]["ground_floor_busy_street"] == {
        **_agg(high)["proposals"]["ground_floor_busy_street"], "value": False, "state": "hold"}
    assert "ground_floor_busy_street" in _agg(ground_busy, high)["conflicts"]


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


def test_triage_first_asks_only_the_class_questions(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    m = _media(repo, lid)[0]
    eng = get_vision_engine("vision_qa_triage_v1")
    fake = FakeQA(ask={"answers": KITCHEN_DW["answers"] + [
        {"question": "elevator", "answer": "present", "cue": "", "confidence": "certain"}]})
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["triage", "ask"]
    assert "elevator" not in qa.answers_of(r) and qa.answers_of(r)["dishwasher"] == "present"
    render = FakeQA(photo_payload=photo("render"))
    assert eng.analyze_media(render, repo, m)["room_type"] == "render"
    assert [s for s, _ in render.calls] == ["triage"]                    # nothing to ask a render


def test_whole_listing_one_batch_then_checks_that_only_demote(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 3)
    eng = get_vision_engine("vision_qa_listing_v1")
    reject = {"class_ok": True, "verdicts": [{"question": "dishwasher", "confirmed": False, "cue": "a cabinet"}]}
    fake = FakeQA(verdict=reject)
    out = eng.analyze_media_batch(fake, repo, _media(repo, lid))
    assert fake.calls[0] == ("listing", 3) and [s for s, _ in fake.calls[1:]] == ["check"] * 3
    assert all(qa.answers_of(r)["dishwasher"] == "not_in_view" for r in out)
    wrong_room = FakeQA(verdict={"class_ok": False, "verdicts": []})
    out = eng.analyze_media_batch(wrong_room, repo, _media(repo, lid))
    assert all(r["room_type"] == "unclear" and r["features"] == [] for r in out)
    failed = FakeQA(verdict=None)                                        # a failed check changes nothing
    out = eng.analyze_media_batch(failed, repo, _media(repo, lid))
    assert all(qa.answers_of(r)["dishwasher"] == "present" for r in out)


def test_refuter_can_only_demote(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    m = _media(repo, lid)[0]
    eng = get_vision_engine("vision_qa_refute_v1")
    misfiled_laundry = photo("unit_room", "other", {"residential_washer_or_dryer": "present"})
    fake = FakeQA(photo_payload=misfiled_laundry, verdict={"class_ok": False, "verdicts": []})
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["propose", "refute"]
    assert r["room_type"] == "unclear" and "laundry" not in _agg(r)["proposals"]
    adder = FakeQA(verdict={"class_ok": True, "verdicts": [
        {"question": "elevator", "confirmed": True, "cue": "invented"}]})   # confirming an unasked q adds nothing
    r = eng.analyze_media(adder, repo, m)
    assert "elevator" not in qa.answers_of(r) and qa.answers_of(r)["dishwasher"] == "present"


def test_ledger_reuse_answers_by_text_when_the_evidence_settles_it(repo, tmp_path):
    lid, ids = _listing_with_photos(repo, tmp_path, 1)
    m = _media(repo, lid)[0]
    conn = db.connect()
    vstore.write_vision(conn, ids[0], lid, "vision_ledger_v1", "gpt-5-mini", "h", {
        "room_type": "kitchen", "caption": "a kitchen with a dishwasher",
        "features": [{"name": "dishwasher", "value": "stainless dishwasher", "basis": "observed",
                      "confidence": 0.9, "cue": "left of the sink"}], "red_flags": [], "parse_status": "analyzed"})
    conn.close()
    eng = get_vision_engine("vision_qa_ledger_v1")
    settled = json.dumps(KITCHEN_DW)
    fake = FakeQA(text=settled)
    r = eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["text"]                        # no image left the machine
    assert qa.answers_of(r)["dishwasher"] == "present"
    assert r["features"][0]["cue"].startswith("from the Ledger evidence")
    unsettled = photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "unresolved"})
    fake = FakeQA(text="```json\n" + json.dumps(unsettled) + "\n```")
    eng.analyze_media(fake, repo, m)
    assert [s for s, _ in fake.calls] == ["text", "vision"]              # falls back to the photo


def test_ledger_reuse_without_a_ledger_row_reads_the_photo(repo, tmp_path):
    lid, _ = _listing_with_photos(repo, tmp_path, 1)
    fake = FakeQA()
    get_vision_engine("vision_qa_ledger_v1").analyze_media(fake, repo, _media(repo, lid)[0])
    assert [s for s, _ in fake.calls] == ["vision"]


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
    results = {1: res("unit_room", "other", {"residential_washer_or_dryer": "present"}, 1),   # the §1 failure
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
    assert lv["fields"]["dishwasher"]["agree"] == 1 and lv["fields"]["dishwasher"]["fill"] == 1
    assert cost["calls"] == 1 and other["calls"] == 0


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
