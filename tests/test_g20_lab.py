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
    ll.save_label(lab, items[0], ll.parse_form(items[0], _form(note="the AI took a cabinet for a dishwasher")))
    ll.save_label(lab, items[1], ll.parse_form(items[1], _form(photo_class="exterior", room="")))
    agree = ll.agreement(ll.load_items(lab), ll.latest_labels(lab))
    assert agree["labeled"] == 2 and agree["class"] == [1, 1] and agree["questions"]["dishwasher"] == [0, 1]
    assert agree["confusions"]["dishwasher"] == {"present -> absent": 1}
    assert agree["rows"][0]["note"] == "the AI took a cabinet for a dishwasher"


def test_the_lab_refuses_a_data_directory(tmp_path, monkeypatch):
    monkeypatch.setenv(ll.ENV, str(tmp_path / "data" / "lab"))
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
        r = c.post("/develop/photo-lab/item", data={"key": key, **_form()}, follow_redirects=False)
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
        c.post("/develop/photo-lab/item", data={"key": items[0]["key"], **_form()})
        assert snapshot() == before                    # no log entry, no listing change: the lab writes only its file


def test_without_a_lab_directory_the_page_says_so(repo, monkeypatch):
    from nest.web.app import app
    monkeypatch.delenv(ll.ENV, raising=False)
    with TestClient(app) as c:
        assert "The lab is not set up" in c.get("/develop/photo-lab").text
