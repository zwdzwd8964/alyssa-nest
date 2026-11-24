"""G20 — the photo labeling lab (nest/vision/label_lab.py, /develop/photo-lab): the Human's labels are
validated against the questionnaire, appended (never rewritten), compared with the pre-analysis, and the
pages serve only the photos the lab manifest names. No provider call, no database write."""
import json

import pytest
from starlette.testclient import TestClient

from nest import db
from nest.models import Listing
from nest.vision import label_lab as ll
from nest.vision import questionnaire as qa
from nest.vision import store as vstore
from nest.web import auth

ENGINE = "vision_qa_refute_v1"
KITCHEN = {"photo_class": "unit_room", "room": "kitchen", "summary": "A kitchen with a dishwasher.",
           "answers": [{"question": "room_in_full", "answer": "most_of_room", "cue": "whole kitchen", "confidence": "certain"},
                       {"question": "dishwasher", "answer": "present", "cue": "panel left of the sink",
                        "confidence": "probable"}]}


def _setup(repo, tmp_path, monkeypatch):
    lid = repo.add_listing(Listing(address="1 Lab Street", rent=1900, source="streeteasy"))
    conn = db.connect()
    ids = []
    for i in range(2):
        img = tmp_path / ("m%d.webp" % i)
        img.write_bytes(b"RIFF0000WEBPVP8 lab-%d" % i)
        ids.append(conn.execute("INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
                                "download_status, created_at, position) VALUES (?,?,?,?,?,?,?)",
                                (lid, "https://photos.example/%d.webp" % i, "gallery", str(img), "done", "now",
                                 i)).lastrowid)
    conn.commit()
    vstore.write_vision(conn, ids[0], lid, ENGINE, "gpt-5-mini", "h0", qa.normalize(KITCHEN, ids[0]),
                        engine_version="4")
    lab = tmp_path / "lab"
    try:
        items = ll.build_items(conn, [(lid, ids[0]), (lid, ids[1])], "t", ENGINE, image_dirs=[])
    finally:
        conn.close()
    ll.write_manifest(lab, "t", items)
    monkeypatch.setenv(ll.ENV, str(lab))
    return lid, ids, lab, items


def _form(**kw):
    base = {"photo_class": "unit_room", "room": "kitchen", "q_room_in_full": "most_of_room",
            "q_dishwasher": "absent", "description": "A galley kitchen; no dishwasher, the panel is a cabinet.",
            "n_dishwasher": "that panel is a cabinet door"}
    base.update(kw)
    return base


def test_the_manifest_carries_the_reading_and_the_listing(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    it = items[0]
    assert it["key"] == "t:%d" % ids[0] and it["ai"]["photo_class"] == "unit_room" and it["ai"]["room"] == "kitchen"
    assert it["ai"]["answers"]["dishwasher"] == {"answer": "present", "cue": "panel left of the sink",
                                                 "confidence": "probable", "basis": "observed"}
    assert it["ai"]["description"] == "A kitchen with a dishwasher."
    assert [p["media_id"] for p in it["listing"]["photos"]] == ids and items[1]["ai"] is None
    assert [i["key"] for i in ll.load_items(lab)] == [i["key"] for i in items]


def test_a_label_is_validated_appended_and_diffed(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    human = ll.parse_form(items[0], _form())
    rec = ll.save_label(lab, items[0], human, 12.5)
    assert rec["diff"] == ["answer:dishwasher", "description"] and rec["seconds"] == 12.5
    assert human["notes"] == {"dishwasher": "that panel is a cabinet door"}
    ll.save_label(lab, items[0], ll.parse_form(items[0], _form(q_dishwasher="present")))
    assert len(ll.label_history(lab)) == 2                                   # append-only
    assert ll.latest_labels(lab)[items[0]["key"]]["human"]["answers"]["dishwasher"] == "present"
    for bad in (_form(photo_class="castle"), _form(room="ballroom"), _form(q_dishwasher="maybe")):
        with pytest.raises(ll.LabError):
            ll.parse_form(items[0], bad)


def test_other_class_or_room_asks_every_question_and_keeps_the_proposal(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    human = ll.parse_form(items[0], _form(photo_class="other", class_other="balcony", q_outlook="trees"))
    assert human["class_other"] == "balcony" and human["room"] == qa.NO_ROOM and human["answers"]["outlook"] == "trees"
    human = ll.parse_form(items[0], _form(room="other", room_other="laundry nook", q_street="quiet_street"))
    assert human["room_other"] == "laundry nook" and human["answers"]["street"] == "quiet_street"


def test_agreement_counts_only_answered_and_lists_differences(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    ll.save_label(lab, items[0], ll.parse_form(items[0], _form(note="the AI took a cabinet for a dishwasher",
                                                                 touched="class,room,q_dishwasher")))
    ll.save_label(lab, items[1], ll.parse_form(items[1], _form(photo_class="exterior", room="", touched="class")))
    agree = ll.agreement(ll.load_items(lab), ll.latest_labels(lab))
    assert agree["labeled"] == 2 and agree["class"] == [1, 1] and agree["questions"]["dishwasher"] == [0, 1]
    assert agree["confusions"]["dishwasher"] == {"present -> absent": 1}
    assert agree["rows"][0]["note"] == "the AI took a cabinet for a dishwasher"


def test_the_lab_refuses_a_data_directory(tmp_path, monkeypatch):
    monkeypatch.setenv(ll.ENV, str(tmp_path / "data" / "lab"))
    with pytest.raises(ll.LabError):
        ll.lab_dir()


def test_the_hubs_own_lab_folder_is_the_one_data_directory_allowed(tmp_path, monkeypatch):
    data = tmp_path / "data"                                  # the hub: NEST_DATA_DIR=/data (its volume)
    monkeypatch.setenv("NEST_DATA_DIR", str(data))
    own = data / ll.HUB_LAB_FOLDER
    monkeypatch.setenv(ll.ENV, str(own))
    assert ll.lab_dir() == own.resolve()
    ll.refuse_data_dir(own / ll.LABELS_FILE)                  # its files too
    ll.write_manifest(own, "t", [])                           # and a write there
    for other in (data, data / "lab", data / "databases", data / "backups",
                  own / ".." / "nest.db", tmp_path / "elsewhere" / "data" / ll.HUB_LAB_FOLDER):
        with pytest.raises(ll.LabError):
            ll.refuse_data_dir(other)
    monkeypatch.delenv("NEST_DATA_DIR")                       # no NEST_DATA_DIR: no exception at all
    with pytest.raises(ll.LabError):
        ll.lab_dir()


def test_the_routes_are_admin_and_serve_only_manifest_photos(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    for path in ("/develop/photo-lab", "/develop/photo-lab/item", "/develop/photo-lab/image",
                 "/develop/photo-lab/agreement", "/develop/photo-lab/export"):
        assert auth.ROUTE_POLICY[("GET", path)] == auth.ADMIN
    assert auth.ROUTE_POLICY[("POST", "/develop/photo-lab/item")] == auth.ADMIN
    key = items[0]["key"]
    with TestClient(app) as c:
        assert "Photo lab" in c.get("/develop/photo-lab").text
        page = c.get("/develop/photo-lab/item", params={"key": key}).text
        assert "panel left of the sink" in page and "What is this photo?" in page
        assert c.get("/develop/photo-lab/image", params={"key": key}).status_code == 200
        assert c.get("/develop/photo-lab/image", params={"key": key, "m": ids[1]}).status_code == 200
        assert c.get("/develop/photo-lab/image", params={"key": key, "m": 999999}).status_code == 404
        assert c.get("/develop/photo-lab/image", params={"key": "t:nope"}).status_code == 404
        r = c.post("/develop/photo-lab/item", data={"key": key, "base": "", **_form()}, follow_redirects=False)
        assert r.status_code == 303 and "saved=" in r.headers["location"]
        assert c.get("/develop/photo-lab/agreement").status_code == 200
        exported = c.get("/develop/photo-lab/export").json()
    assert len(exported["labels"]) == 1 and exported["labels"][0]["human"]["answers"]["dishwasher"] == "absent"
    lines = (lab / ll.LABELS_FILE).read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["key"] == key


def test_rendering_the_lab_makes_no_provider_call_and_writes_no_database(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)

    def snapshot():
        conn = db.connect()
        try:
            return (conn.execute("SELECT COUNT(*) FROM decision_log").fetchone()[0],
                    conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
        finally:
            conn.close()
    with TestClient(app) as c:                         # after the app's own start-up passes
        before = snapshot()
        c.get("/develop/photo-lab/item", params={"key": items[0]["key"]})
        c.post("/develop/photo-lab/item", data={"key": items[0]["key"], "base": "", **_form()})
        assert snapshot() == before                    # no log entry, no listing change: the lab writes only its file


def test_without_a_lab_directory_the_page_says_so(repo, monkeypatch):
    from nest.web.app import app
    monkeypatch.delenv(ll.ENV, raising=False)
    with TestClient(app) as c:
        assert "The lab is not set up" in c.get("/develop/photo-lab").text


# --- the lab review (2026-10-17): nothing typed is ever saved wrong or lost ------------------------------
def test_a_proposed_room_under_a_proposed_class_is_kept_and_both_must_be_named(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    human = ll.parse_form(items[0], _form(photo_class="other", class_other="balcony", room="other",
                                          room_other="terrace off the bedroom"))
    assert human["room"] == "other" and human["room_other"] == "terrace off the bedroom"
    for bad in (_form(photo_class="other", class_other=" "), _form(room="other", room_other="")):
        with pytest.raises(ll.LabError):
            ll.parse_form(items[0], bad)


def test_an_agreeing_label_on_a_photo_without_rooms_is_not_a_difference(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    item = dict(items[0], ai={**items[0]["ai"], "photo_class": "exterior", "room": "", "answers": {},
                              "description": "x"})
    rec = ll.save_label(lab, item, ll.parse_form(item, {"photo_class": "exterior", "description": "x"}))
    assert rec["diff"] == [] and not ll.differs(rec)
    agree = ll.agreement([item], ll.latest_labels(lab))
    assert agree["rows"] == []


def test_a_label_with_a_unicode_line_separator_is_read_back(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    note = "first line second line third\u0085fourth"
    ll.save_label(lab, items[0], ll.parse_form(items[0], _form(note=note)))
    got = ll.latest_labels(lab)[items[0]["key"]]
    assert got["human"]["note"] == note and ll.unreadable_lines(lab) == 0


def test_notes_and_proposals_alone_reach_the_agreement_page(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    agreeing = _form(q_dishwasher="present", description=items[0]["ai"]["description"],
                     n_dishwasher="right answer, wrong cue: that is the oven", new_question="ask about a gas stove")
    ll.save_label(lab, items[0], ll.parse_form(items[0], agreeing))
    ll.save_label(lab, items[1], ll.parse_form(items[1], _form(unusable="1", note="blurry")))
    rows = {r["media_id"]: r for r in ll.agreement(ll.load_items(lab), ll.latest_labels(lab))["rows"]}
    assert rows[ids[0]]["new_question"] == "ask about a gas stove" and rows[ids[1]]["unusable"] is True


def test_touched_and_unanswered_are_recorded(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    human = ll.parse_form(items[0], _form(touched="q_dishwasher,description,evil"))
    assert human["touched"] == ["description", "q_dishwasher"]
    assert "residential_washer_or_dryer" in human["unanswered"] and "dishwasher" not in human["unanswered"]


def test_a_refused_or_stale_save_stores_nothing_and_shows_what_was_typed(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    key = items[0]["key"]
    with TestClient(app) as c:
        r = c.post("/develop/photo-lab/item", data={"key": key, "base": "", **_form(room="", note="typed note")})
        assert r.status_code == 422 and "pick a room for this class" in r.text and "typed note" in r.text
        assert ll.label_history(lab) == []
        c.post("/develop/photo-lab/item", data={"key": key, "base": "", **_form(note="first tab")})
        r = c.post("/develop/photo-lab/item", data={"key": key, "base": "", **_form(note="stale tab")})
        assert r.status_code == 409 and "stale tab" in r.text and len(ll.label_history(lab)) == 1
        newest = ll.latest_labels(lab)[key]["saved_at"]
        r = c.post("/develop/photo-lab/item", data={"key": key, "base": newest, "go": "stay",
                                                    **_form(note="second, on purpose")}, follow_redirects=False)
    assert r.status_code == 303 and ("saved=" + key.replace(":", "%3A")) in r.headers["location"]
    assert [h["human"]["note"] for h in ll.label_history(lab)] == ["first tab", "second, on purpose"]


# --- D25: the interface language (a local translation file; codes, AI words and notes never translated) --
ZH_LEGEND = chr(0x8fd9) + chr(0x5f20) + chr(0x7167) + chr(0x7247)       # built here: no CJK in the repo (I8)
ZH_CLASS = chr(0x6237) + chr(0x5185)
ZH_NOTE = chr(0x6ca1) + chr(0x6709) + chr(0x6d17) + chr(0x7897) + chr(0x673a)


def _locale(lab):
    zh = {"What is this photo?": ZH_LEGEND, "cls:unit_room": ZH_CLASS}
    (lab / ll.LOCALE_FILE).write_text(json.dumps({"strings": zh}, ensure_ascii=False), encoding="utf-8")


def test_the_page_reads_side_by_side_chinese_or_english_and_saves_codes(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    _locale(lab)
    url, key = "/develop/photo-lab/item", items[0]["key"]
    with TestClient(app) as c:
        both = c.get(url, params={"key": key}).text            # side by side by default
        assert ZH_LEGEND in both and "What is this photo?" in both and (ZH_CLASS + " &middot; unit_room") in both
        c.cookies.set(ll.LANG_COOKIE, ll.LOCALE_LANG)
        zh = c.get(url, params={"key": key}).text
        assert ZH_LEGEND in zh and "What is this photo?" not in zh and (ZH_CLASS + " (unit_room)") in zh
        assert "panel left of the sink" in zh                   # the AI's own words are never translated
        c.cookies.set(ll.LANG_COOKIE, "en")
        en = c.get(url, params={"key": key}).text
        assert ZH_LEGEND not in en and "What is this photo?" in en
        c.cookies.set(ll.LANG_COOKIE, ll.LOCALE_LANG)
        c.post(url, data={"key": key, "base": "", **_form(note=ZH_NOTE, description="A galley kitchen.")})
    rec = ll.latest_labels(lab)[key]
    assert rec["human"]["photo_class"] == "unit_room" and rec["human"]["answers"]["dishwasher"] == "absent"
    assert rec["human"]["note"] == ZH_NOTE                       # saved verbatim, never translated
    assert rec["human"]["text_lang"]["note"] == "zh" and rec["human"]["text_lang"]["description"] == "en"


def test_the_instance_default_language_applies_until_the_viewer_picks_one(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    _locale(lab)
    url, key = "/develop/photo-lab/item", items[0]["key"]
    monkeypatch.setenv(ll.LANG_DEFAULT_ENV, "en")             # the hub: English first
    with TestClient(app) as c:
        en = c.get(url, params={"key": key}).text
        assert ZH_LEGEND not in en and "What is this photo?" in en and "Side by side" in en   # the switch stays
        c.cookies.set(ll.LANG_COOKIE, ll.LOCALE_LANG)         # the viewer's pick wins
        zh = c.get(url, params={"key": key}).text
        assert ZH_LEGEND in zh and "What is this photo?" not in zh
    monkeypatch.setenv(ll.LANG_DEFAULT_ENV, "klingon")        # not a mode: side by side, as before
    assert ll.lang_mode("", {"x": "y"}) == "both" and ll.lang_mode("", {}) == "en"


def test_without_a_translation_file_the_page_is_english_only(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    with TestClient(app) as c:
        c.cookies.set(ll.LANG_COOKIE, ll.LOCALE_LANG)
        page = c.get("/develop/photo-lab/item", params={"key": items[0]["key"]}).text
    assert "What is this photo?" in page and "Side by side" not in page


def test_the_strings_page_lists_every_string_and_what_is_missing(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    _locale(lab)
    keys = [k for k, _en in ll.ui_strings()]
    assert "What is this photo?" in keys and "q:dishwasher" in keys and ll.STALE_SAVE in keys
    assert auth.ROUTE_POLICY[("GET", "/develop/photo-lab/strings")] == auth.ADMIN
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/strings").text
    assert ZH_LEGEND in page and ("%d without a translation" % (len(keys) - 2)) in page.replace("&middot;", "")


def test_free_text_language_is_recorded_not_translated():
    assert ll.text_lang("bright, two windows") == "en"
    assert ll.text_lang(ZH_NOTE) == "zh" and ll.text_lang(ZH_NOTE + " dishwasher") == "mixed"
    assert ll.text_lang("  ") == ""


# --- several rooms in one photo (2026-10-17) ----------------------------------------------------------
def test_a_photo_may_show_several_rooms_and_asks_each_rooms_questions(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    assert ll.asked_questions("unit_room", ["kitchen", "living_room"]) == [
        q for q in qa.QUESTION_ORDER if q in set(qa.applicable("unit_room", "kitchen"))
        | set(qa.applicable("unit_room", "living_room"))]
    key = items[0]["key"]
    with TestClient(app) as c:
        c.post("/develop/photo-lab/item", data={"key": key, "base": "", **_form(
            room=["living_room", "kitchen"], q_natural_light="bright", q_windows="2", touched="room")})
    rec = ll.latest_labels(lab)[key]
    assert rec["human"]["rooms"] == ["kitchen", "living_room"] and rec["human"]["room"] == "kitchen"
    assert rec["human"]["answers"]["natural_light"] == "bright" and rec["human"]["answers"]["dishwasher"] == "absent"
    assert "room" in rec["diff"]                                  # more than the AI's one room: reviewed
    agree = ll.agreement(ll.load_items(lab), ll.latest_labels(lab))
    assert agree["room"] == [1, 1]                                # the AI's kitchen is among the Human's rooms
    with pytest.raises(ll.LabError):
        ll.parse_form(items[0], _form(room=["kitchen", "ballroom"]))


# --- v2 (D26-D29): judgments, panels, Claude's labels shown for the Human to correct --------------------
CLAUDE_RAW = {"photo_class": "unit_room", "rooms": ["kitchen", "lobby"], "answers": {"dishwasher": "present",
              "room_in_full": "most_of_room", "street": "busy_avenue"},
              "description": "A narrow galley kitchen, about 5-7 m2.", "description_zh": "ZH",
              "judgments": {"scores": {"light": {"score": 2, "note": "one small window"}, "finish": {"score": 4, "note": "new"}},
                            "era": {"value": "prewar", "cue": "brick"}, "area_m2": [5, 7], "area_basis": "counter 0.6 m",
                            "evidence": "direct", "flags": ["wide_angle", "nonsense"], "verdict": "Tight but new.",
                            "verdict_zh": "VZH"},
              "panels": [], "note": ""}


def test_claude_labels_are_validated_and_kept_apart_from_the_humans(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    lab_ = ll.clean_claude_label(items[0], CLAUDE_RAW)
    assert lab_["rooms"] == ["kitchen"] and "street" not in lab_["answers"]          # outside the class / rooms
    assert lab_["judgments"]["flags"] == ["wide_angle"] and lab_["judgments"]["area_sqft"] == [55, 75]
    assert lab_["judgments"]["verdict_zh"] == "VZH" and lab_["description_zh"] == "ZH"
    ll.save_claude_label(lab, items[0], lab_, "claude-opus-5-5", run="t")
    assert ll.latest_claude(lab)[items[0]["key"]]["label"]["judgments"]["scores"]["light"]["score"] == 2
    assert ll.label_history(lab) == []                                             # the Human's file untouched
    shown = ll.shown_label(items[0], ll.latest_claude(lab)[items[0]["key"]])
    assert shown["source"] == "claude" and shown["answers"]["dishwasher"]["earlier"] == "present"


def test_the_humans_corrections_of_claude_are_recorded_field_by_field(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    ll.save_claude_label(lab, items[0], ll.clean_claude_label(items[0], CLAUDE_RAW), "claude-opus-5-5")
    shown = ll.shown_label(items[0], ll.latest_claude(lab)[items[0]["key"]])
    form = _form(q_dishwasher="present", j_light="3", jn_light="two windows in fact", j_finish="4", era="postwar",
                 area_lo="9", area_hi="12", evidence="direct", flags=["wide_angle", "exposure_edited"],
                 verdict="Bigger than it looks.", p0_name="left", p0_class="unit_room", p0_rooms="kitchen",
                 p0_lo="5", p0_hi="6")
    human = ll.parse_form(items[0], form)
    rec = ll.save_label(lab, items[0], human, shown=shown)
    assert human["judgments"]["scores"]["light"] == {"score": 3, "note": "two windows in fact"}
    assert human["judgments"]["area_m2"] == [9.0, 12.0] and human["verdict"] == "Bigger than it looks."
    assert human["panels"][0]["rooms"] == ["kitchen"] and human["panels"][0]["area_m2"] == [5.0, 6.0]
    assert rec["shown_source"] == "claude"
    assert {"score:light", "era", "area", "flags", "panels"} <= set(rec["diff_shown"])
    assert "score:finish" not in rec["diff_shown"]


def test_the_review_page_shows_claudes_text_apart_from_the_humans(repo, tmp_path, monkeypatch):
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    ll.save_claude_label(lab, items[0], ll.clean_claude_label(items[0], CLAUDE_RAW), "claude-opus-5-5")
    ll.save_claude_listing(lab, "t", lid, {"total_area_m2": [30, 38], "building_era": "prewar", "finish": 4,
                                           "light": 3, "verdict": "A fair studio for one."}, "claude-opus-5-5")
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": items[0]["key"]}).text
    assert "A narrow galley kitchen, about 5-7 m2." in page                     # Claude's description, read-only
    assert '<textarea class="note desc" name="description" placeholder="Describe what matters in this photo, in your own words"></textarea>' in page
    assert "A fair studio for one." in page and "30&ndash;38 m&sup2;" in page   # the listing summary
    assert "Claude labeled this photo at" in page and "one small window" in page


def test_a_reopened_photo_shows_the_humans_own_judgments_not_claudes(repo, tmp_path, monkeypatch):
    """The form re-shows the Human's saved scores and era (a re-save must never write Claude's back as theirs)."""
    from nest.web.app import app
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    ll.save_claude_label(lab, items[0], ll.clean_claude_label(items[0], CLAUDE_RAW), "claude-opus-5-5")
    shown = ll.shown_label(items[0], ll.latest_claude(lab)[items[0]["key"]])
    human = ll.parse_form(items[0], _form(j_light="5", era="postwar"))
    ll.save_label(lab, items[0], human, shown=shown)
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": items[0]["key"]}).text
    assert 'name="j_light" value="5" checked' in page and 'name="j_light" value="2" checked' not in page
    assert 'name="era" value="postwar" checked' in page and 'name="era" value="prewar" checked' not in page


# --- the self-review patrol (2026-11-23) -------------------------------------------------------------
def test_agreement_counts_only_what_the_human_set_and_keeps_an_unchanged_prefill_apart(repo, tmp_path, monkeypatch):
    lid, ids, lab, items = _setup(repo, tmp_path, monkeypatch)
    # the Human left the pre-selected class, room and dishwasher answer as they were: not their agreement
    kept = _form(q_dishwasher="present", touched="description")
    ll.save_label(lab, items[0], ll.parse_form(items[0], kept))
    agree = ll.agreement(ll.load_items(lab), ll.latest_labels(lab))
    assert agree["class"] == [0, 0] and agree["room"] == [0, 0] and agree["questions"] == {}
    assert agree["kept"] == {"class": [1, 1], "room": [1, 1], "questions": [2, 2]}
    assert agree["confusions"] == {}
    # the same values, set by the Human: now they count
    ll.save_label(lab, items[0], ll.parse_form(items[0], dict(kept, touched="class,room,q_dishwasher")))
    agree = ll.agreement(ll.load_items(lab), ll.latest_labels(lab))
    assert agree["class"] == [1, 1] and agree["questions"]["dishwasher"] == [1, 1]
    assert agree["kept"] == {"class": [0, 0], "room": [0, 0], "questions": [1, 1]}      # room_in_full still kept


def test_a_score_left_as_claude_gave_it_is_no_zero_gap(tmp_path):
    lab = tmp_path / "lab"
    lab.mkdir()
    scores = lambda **kw: {"scores": {d: {"score": kw.get(d, 3)} for d in ll.SCORE_DIMS}, "area_m2": [10, 12]}
    rec = {"key": "t:1", "media_id": 1, "saved_at": "2026-11-23T00:00:00Z", "shown_source": "claude",
           "shown": {"photo_class": "unit_room", "rooms": ["kitchen"], "judgments": scores()},
           "human": {"photo_class": "unit_room", "rooms": ["kitchen"], "room": "kitchen",
                     "judgments": dict(scores(light=5), area_m2=[10, 12]), "touched": ["j_light"]}}
    (lab / ll.LABELS_FILE).write_text(json.dumps(rec) + "\n", encoding="utf-8")
    got = ll.claude_agreement(ll.latest_labels(lab))
    assert got["score_gap"] == {"light": [2.0, 1]}                      # only the score the Human set
    assert got["score_kept"] == {d: 1 for d in ll.SCORE_DIMS if d != "light"}
    assert got["area"] == [0, 0] and got["area_kept"] == 1                # an untouched area is no overlap
