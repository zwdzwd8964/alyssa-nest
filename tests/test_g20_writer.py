"""G20 §3.6 — the photo answers reach the six fields (evolution/G20-photo-answers.md).

Load-bearing (I2 / I6 / I7 and the Human's D4–D6, D19, D20):

- presence fills an unknown field with ``from: 'photos'`` provenance (photos, media_vision rows,
  cues); a HELD answer (absence, a deal-breaker trigger, light, an elevator on a high or unknown
  floor) never reaches the field and changes no score;
- the photos are the description's equal: they agree -> corroboration; they disagree and neither is
  approved -> the field is UNKNOWN with a dispute and a zero-weight ``photo_conflict_`` flag, and G18
  does not refill it; a stronger source keeps its value; a hand-set value is never touched;
- approving an answer is a hand-set value that Undo takes back; rejecting one retracts it;
- a run that changes nothing writes nothing; nothing here imports nest.vision into the scorer.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from nest import data_foundation as df, db, services
from nest.domain import nyc_rules
from nest.enrichment import photo_evidence as pe
from nest.models import Listing, utcnow_iso
from nest.seed import default_preferences
from nest.vision import photo_answers as pa
from nest.vision import questionnaire as qa
from nest.vision import store as vstore
from nest.vision.engines import get_vision_engine

ROOT = Path(__file__).resolve().parents[1]
ENGINE = "vision_qa_refute_v1"


# --- helpers -----------------------------------------------------------------------------------
def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3500)


def _add(repo, **kw):
    kw.setdefault("source", "streeteasy")
    kw.setdefault("rent", 2500.0)
    kw.setdefault("address", "1 Photo Street")
    l = Listing(**kw)
    return repo.add_listing(l)


def _run(fn, *a, **kw):
    conn = db.connect()
    try:
        out = fn(conn, *a, **kw)
        conn.commit()
        return out
    finally:
        conn.close()


def _prop(value, state="fill", media=(11,), cue="a cue", reason="the photos say so"):
    return {"value": value, "state": state, "reason": reason, "media_ids": list(media), "cues": [cue]}


def _rollup(**props):
    return {"proposals": props, "conflicts": {}, "photos": {"analyzed": 3, "raw_only": 0, "by_class": {}},
            "light": {}}


def _apply(lid, rollup=None, **kw):
    kw.setdefault("engine", ENGINE)
    kw.setdefault("model", "gpt-5-mini")
    kw.setdefault("engine_version", "4")
    kw.setdefault("mv_ids", {11: 101, 12: 102})
    kw.setdefault("read_at", "2026-10-16T12:00:00Z")
    if rollup is None:
        for k in ("engine", "model", "engine_version", "mv_ids", "read_at"):
            kw.pop(k)
    return _run(df.apply_photo_evidence, lid, rollup, **kw)


def _text(lid, text):
    return _run(df.apply_note_evidence, lid, text, True)


def _rec(repo, lid):
    return pe.record(repo.get_listing(lid).attributes)


def _entry(repo, lid, t):
    return (repo.get_listing(lid).attributes.get("derived") or {}).get(t)


def _photo_logs(repo, lid):
    return [d for d in repo.list_decisions() if d.event_type == pe.EVENT and d.listing_id == lid]


def _rescore(repo, lid):
    return services.score_and_store(repo, repo.get_listing(lid), log=False)


def _codes(score):
    return {f["code"] for f in score.flags}


def _dim(score, key):
    return next(d for d in score.breakdown if d["key"] == key)


# --- fill, hold, provenance --------------------------------------------------------------------
def test_presence_fills_an_unknown_field_with_photo_provenance(repo):
    _seed(repo)
    lid = _add(repo)
    rep = _apply(lid, _rollup(dishwasher=_prop(True, media=(11, 12), cue="dishwasher panel left of the sink")))
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is True and rep["wrote"] and rep["changes"]["dishwasher"][:3] == [None, True, "photos"]
    e = _entry(repo, lid, "dishwasher")
    assert e["from"] == "photos" and e["value"] is True and e["media_ids"] == [11, 12]
    assert e["media_vision_ids"] == [101, 102] and e["cues"] == ["dishwasher panel left of the sink"]
    assert e["engine"] == ENGINE and e["model"] == "gpt-5-mini" and e["supersedes"] is None
    assert _rec(repo, lid)["status"] == {"dishwasher": "filled"}
    logs = _photo_logs(repo, lid)
    assert len(logs) == 1 and logs[0].payload["changes"]["dishwasher"][:2] == [None, True]
    s = _rescore(repo, lid)
    assert "from photos: dishwasher panel left of the sink" in _dim(s, "dishwasher")["detail"]


def test_a_held_answer_never_reaches_the_field_or_the_score(repo):
    _seed(repo)
    lid = _add(repo)
    before = _rescore(repo, lid)
    rep = _apply(lid, _rollup(has_bedroom_window=_prop(False, "hold"),
                              ground_floor_busy_street=_prop(True, "hold")))
    l = repo.get_listing(lid)
    assert "has_bedroom_window" not in l.attributes and "ground_floor_busy_street" not in l.attributes
    assert set(pe.pending(l.attributes)) == {"has_bedroom_window", "ground_floor_busy_street"}
    assert sorted(rep["held_new"]) == ["ground_floor_busy_street", "has_bedroom_window"] and not rep["changes"]
    after = _rescore(repo, lid)
    assert after.blocked is False and after.total == before.total
    assert "held for approval" in _photo_logs(repo, lid)[0].summary


@pytest.mark.parametrize("floor,state", [(None, "held"), (6, "held"), (5, "held"), (3, "filled")])
def test_an_elevator_is_held_on_a_high_or_unknown_floor_d19(repo, floor, state):
    lid = _add(repo, floor=floor)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    l = repo.get_listing(lid)
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == state
    assert l.walkup_or_elevator == ("elevator" if state == "filled" else "unknown")


def test_the_d19_floor_matches_the_high_walkup_rule(repo):
    assert pe.HIGH_WALKUP_FLOOR == nyc_rules.WALKUP_FLOOR_LIMIT
    repo.set_setting("walkup_floor_limit", 3)                         # a stricter limit holds sooner
    lid = _add(repo, floor=3)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "held"
    repo.set_setting("walkup_floor_limit", 9)                         # a looser one never goes above 5
    lid = _add(repo, floor=6)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "held"


def test_a_second_run_with_the_same_readings_writes_nothing(repo):
    lid = _add(repo, floor=2)
    roll = _rollup(dishwasher=_prop(True), walkup_or_elevator=_prop("elevator"),
                   has_bedroom_window=_prop(False, "hold"))
    _apply(lid, roll)
    n = len(_photo_logs(repo, lid))
    conn = db.connect()
    try:
        before = conn.total_changes
        rep = df.apply_photo_evidence(conn, lid, roll, engine=ENGINE, model="gpt-5-mini", engine_version="4",
                                      mv_ids={11: 101, 12: 102}, read_at="2026-10-16T12:00:00Z")
        rep2 = df.apply_photo_evidence(conn, lid, None)          # the stored record, re-applied at $0
        assert conn.total_changes == before
        conn.commit()
    finally:
        conn.close()
    assert not rep["wrote"] and not rep2["wrote"] and len(_photo_logs(repo, lid)) == n


def test_a_reread_that_no_longer_supports_a_value_retracts_it(repo):
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True)))
    rep = _apply(lid, _rollup(), read_at="2026-10-17T00:00:00Z")
    l = repo.get_listing(lid)
    assert "dishwasher" not in l.attributes and "dishwasher" not in (l.attributes.get("derived") or {})
    assert rep["changes"]["dishwasher"][:3] == [True, None, "retract"]


def test_a_value_changed_since_is_kept_and_the_photo_entry_superseded(repo):
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True)))
    conn = db.connect()
    attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
    attrs["dishwasher"] = False                                       # someone else changed it since
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
    conn.commit()
    conn.close()
    _apply(lid, None)
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is False and "dishwasher" not in l.attributes["derived"]
    assert any(e.get("from") == "photos" for e in _rec(repo, lid)["superseded"])


# --- D6: the photos and the description ---------------------------------------------------------
def test_photos_that_agree_with_the_description_corroborate_it(repo):
    lid = _add(repo)
    _text(lid, "Dishwasher.")
    _apply(lid, _rollup(dishwasher=_prop(True)))
    assert _entry(repo, lid, "dishwasher")["from"] == "listing_text"
    assert _rec(repo, lid)["status"]["dishwasher"] == "corroborated" and not _rec(repo, lid)["conflicts"]


def test_disagreeing_with_the_description_leaves_the_field_unknown_with_a_flag(repo):
    _seed(repo)
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    assert repo.get_listing(lid).walkup_or_elevator == "walkup"
    rep = _apply(lid, _rollup(walkup_or_elevator=_prop("elevator", cue="elevator doors in the lobby")))
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "unknown" and "walkup_or_elevator" not in l.attributes["derived"]
    assert rep["changes"]["walkup_or_elevator"][:3] == ["walkup", "unknown", "dispute"]
    c = pe.text_dispute(l.attributes, "walkup_or_elevator")
    assert c["photos"] == "elevator" and c["kept"] == "walkup" and c["text_entry"]["from"] == "listing_text"
    s = _rescore(repo, lid)
    assert "photo_conflict_walkup_or_elevator" in _codes(s)
    assert "disputed: the photos say" in _dim(s, "elevator")["detail"]
    # G18 reads the same description again: it does NOT refill the disputed field
    _text(lid, "Walk-up building.")
    _run(df.apply_note_evidence, lid)
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "unknown"
    assert l.attributes["note_evidence"]["facts"]["walkup_or_elevator"]["status"] == "disputed"


def test_a_dispute_closes_when_the_description_comes_round(repo):
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    _text(lid, "Elevator building.")                                  # the text now agrees
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "elevator" and _entry(repo, lid, "walkup_or_elevator")["from"] == "listing_text"
    assert not pe.conflicts(l.attributes) and _rec(repo, lid)["status"]["walkup_or_elevator"] == "corroborated"


def test_a_description_that_stops_saying_it_lets_the_photos_fill(repo):
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    _text(lid, "A quiet block.")
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "elevator" and _entry(repo, lid, "walkup_or_elevator")["from"] == "photos"
    assert not pe.conflicts(l.attributes)


def test_a_description_arriving_after_the_photos_opens_the_dispute_in_the_same_pass(repo):
    lid = _add(repo, floor=3)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    assert repo.get_listing(lid).walkup_or_elevator == "elevator"
    rep = _text(lid, "Walk-up building.")
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "unknown" and pe.text_dispute(l.attributes, "walkup_or_elevator")
    assert rep["photo"]["changes"]["walkup_or_elevator"][1] == "unknown"
    assert not [c for c in l.attributes["note_evidence"].get("conflicts") or []
                if c.get("target") == "walkup_or_elevator"]      # D6 is the photos' dispute, not a G18 one


def test_laundry_in_unit_and_in_building_never_dispute(repo):
    lid = _add(repo)
    _text(lid, "Laundry in building.")
    _apply(lid, _rollup(laundry=_prop("in_unit", cue="stacked washer-dryer in the hall closet")))
    l = repo.get_listing(lid)
    assert l.laundry == "in_unit" and _entry(repo, lid, "laundry")["supersedes"]["from"] == "listing_text"
    assert not pe.conflicts(l.attributes)
    _apply(lid, _rollup())                                            # the photos take it back
    l = repo.get_listing(lid)
    assert l.laundry == "in_building" and _entry(repo, lid, "laundry")["from"] == "listing_text"


# --- the ladder ---------------------------------------------------------------------------------
def test_a_stronger_source_keeps_its_value_and_the_disagreement_shows(repo):
    _seed(repo)
    lid = _add(repo)
    conn = db.connect()
    attrs = {"dishwasher": False, "derived": {"dishwasher": {"from": "structured", "value": False, "at": "x"}}}
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
    conn.commit()
    conn.close()
    _apply(lid, _rollup(dishwasher=_prop(True)))
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is False and _rec(repo, lid)["status"]["dishwasher"] == "kept"
    c = pe.open_conflicts(l.attributes)[0]
    assert c["kind"] == "kept" and c["kept_from"] == "from the listing page"
    s = _rescore(repo, lid)
    assert "photo_conflict_dishwasher" in _codes(s)
    # the flag is worth nothing: the same total without it
    conn = db.connect()
    a = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
    a["photo_evidence"]["conflicts"] = []
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(a), lid))
    conn.commit()
    conn.close()
    assert _rescore(repo, lid).total == s.total


def test_an_amenity_slug_replaces_a_value_the_photos_hold(repo):
    lid = _add(repo)
    _apply(lid, _rollup(laundry=_prop("in_building")))
    conn = db.connect()
    a = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
    a["amenities"] = ["washer_dryer"]
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(a), lid))
    conn.commit()
    conn.close()
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.laundry == "in_unit" and _entry(repo, lid, "laundry")["from"] == "amenities"
    assert _entry(repo, lid, "laundry")["supersedes"]["from"] == "photos"
    assert _rec(repo, lid)["status"]["laundry"] == "compatible"


def test_a_hand_set_value_is_never_touched_and_the_photos_become_a_suggestion(repo):
    lid = _add(repo)
    conn = db.connect()
    attrs = {"dishwasher": False, "derived": {"dishwasher": {"from": "human", "value": False, "verdict": "confirm",
                                                             "prior": None, "at": utcnow_iso()}}}
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
    conn.commit()
    conn.close()
    _apply(lid, _rollup(dishwasher=_prop(True)))
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is False and _rec(repo, lid)["status"]["dishwasher"] == "locked"
    assert l.attributes[df.SUGGESTIONS_KEY][0]["from"] == "photos" and l.attributes[df.SUGGESTIONS_KEY][0]["seen"] is True


# --- verdicts (D20) -----------------------------------------------------------------------------
def test_approving_a_held_answer_is_a_hand_set_value_that_undo_takes_back(repo):
    _seed(repo)
    lid = _add(repo)
    _apply(lid, _rollup(has_bedroom_window=_prop(False, "hold", cue="bare wall, no window")))
    with pytest.raises(df.CorrectionError):
        _run(df.confirm_photo_answer, lid, "has_bedroom_window", seen=df.reading_token(True))   # stale page
    out = _run(df.confirm_photo_answer, lid, "has_bedroom_window", seen=df.reading_token(False))
    l = repo.get_listing(lid)
    e = _entry(repo, lid, "has_bedroom_window")
    assert l.attributes["has_bedroom_window"] is False and e["from"] == "human" and e["via"] == "photos"
    assert e["photos"]["media_ids"] == [11] and _rec(repo, lid)["status"]["has_bedroom_window"] == "locked"
    assert _rescore(repo, lid).blocked is True                        # the deal-breaker counts once approved (D5)
    assert "(from the photos)" in _dim(_rescore(repo, lid), "no_bedroom_window")["detail"]
    undo = _run(df.undo_fact_correction, lid, "has_bedroom_window", out["at"])
    l = repo.get_listing(lid)
    assert undo["ok"] and "has_bedroom_window" not in l.attributes
    assert _rec(repo, lid)["status"]["has_bedroom_window"] == "held" and _rescore(repo, lid).blocked is False


def test_rejecting_a_filled_answer_retracts_it_and_undoing_the_rejection_restores_it(repo):
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True)))
    _run(df.reject_photo_answer, lid, "dishwasher", seen=df.reading_token(True))
    l = repo.get_listing(lid)
    assert "dishwasher" not in l.attributes and _rec(repo, lid)["status"]["dishwasher"] == "rejected"
    _apply(lid, _rollup(dishwasher=_prop(True)), read_at="2026-10-18T00:00:00Z")    # a re-read: still rejected
    assert "dishwasher" not in repo.get_listing(lid).attributes
    at = _rec(repo, lid)["rejected"]["dishwasher"]["at"]
    assert not _run(df.unreject_photo_answer, lid, "dishwasher", "wrong-at")["ok"]
    assert _run(df.unreject_photo_answer, lid, "dishwasher", at)["ok"]
    assert repo.get_listing(lid).attributes["dishwasher"] is True
    verdicts = [d.payload.get("verdict") for d in _photo_logs(repo, lid)]
    assert "reject" in verdicts and "clear" in verdicts


def test_rejecting_a_disputed_answer_gives_the_field_back_to_the_description(repo):
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    _run(df.reject_photo_answer, lid, "walkup_or_elevator", seen=df.reading_token("elevator"))
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "walkup" and _entry(repo, lid, "walkup_or_elevator")["from"] == "listing_text"
    assert not pe.conflicts(l.attributes)


def test_approving_the_description_side_closes_the_photo_dispute_and_undo_reopens_it(repo):
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    out = _run(df.correct_fact, lid, "walkup_or_elevator", "confirm", seen=df.reading_token("walkup"))
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "walkup" and not pe.conflicts(l.attributes)
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "locked"
    assert _run(df.undo_fact_correction, lid, "walkup_or_elevator", out["at"])["ok"]
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "unknown" and pe.text_dispute(l.attributes, "walkup_or_elevator")
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "disputed"


def test_verdicts_refuse_what_they_cannot_judge(repo):
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True)))
    for fn, target in ((df.confirm_photo_answer, "laundry"), (df.reject_photo_answer, "cat_friendly")):
        with pytest.raises(df.CorrectionError):
            _run(fn, lid, target)
    _run(df.confirm_photo_answer, lid, "dishwasher")
    with pytest.raises(df.CorrectionError):                           # already set by hand
        _run(df.reject_photo_answer, lid, "dishwasher")


# --- the job and the red lines -------------------------------------------------------------------
def _gallery(repo, tmp_path, lid, n):
    conn = db.connect()
    ids = []
    for i in range(n):
        img = tmp_path / ("g%d-%d.webp" % (lid, i))
        img.write_bytes(b"RIFF0000WEBPVP8 fake-%d-%d" % (lid, i))
        ids.append(conn.execute(
            "INSERT INTO listing_media (listing_id, source_url, variant, local_path, download_status, created_at, "
            "position) VALUES (?,?,?,?,?,?,?)", (lid, "http://x/%d/%d.webp" % (lid, i), "gallery", str(img), "done",
                                                 "now", i)).lastrowid)
    conn.commit()
    conn.close()
    return ids


def _reading(lid, mid, payload, version=None, model="gpt-5-mini"):
    conn = db.connect()
    try:
        vstore.write_vision(conn, mid, lid, ENGINE, model, "h%d" % mid, qa.normalize(payload, mid),
                            engine_version=version or get_vision_engine(ENGINE).version)
    finally:
        conn.close()


def _photo(cls, room, answers):
    return {"photo_class": cls, "room": room, "summary": "a photo",
            "answers": [{"question": q, "answer": a, "cue": "cue for " + q, "confidence": "probable"}
                        for q, a in answers.items()]}


def test_the_job_pools_stored_readings_of_the_current_version_and_rescores(repo, tmp_path):
    _seed(repo)
    lid = _add(repo)
    m1, m2 = _gallery(repo, tmp_path, lid, 2)
    _reading(lid, m1, _photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present"}))
    _reading(lid, m2, _photo("common_area", "laundry_room", {"shared_laundry": "present"}), version="1")
    rep = pa.apply_listing(repo, lid)
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is True and l.laundry == "unknown"   # the old-version reading never counts
    e = _entry(repo, lid, "dishwasher")
    conn = db.connect()
    mv = conn.execute("SELECT id FROM media_vision WHERE media_id = ? AND engine = ?", (m1, ENGINE)).fetchone()[0]
    conn.close()
    assert e["media_ids"] == [m1] and e["media_vision_ids"] == [mv] and rep["photos"] == 1
    assert repo.latest_score(lid) is not None
    assert pa.apply_listing(repo, lid)["wrote"] is False                # a second pass changes nothing
    other = _add(repo)
    assert pa.apply_listing(repo, other)["skipped"] == "no reading"
    assert pe.KEY not in repo.get_listing(other).attributes


def test_the_scorer_and_the_writer_never_import_vision():
    code = ("import sys; import nest.scoring.weighted_rule_scorer, nest.recommend, nest.data_foundation, "
            "nest.enrichment.evidence; print(sorted(m for m in sys.modules if m.startswith('nest.vision')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
    for rel in ("nest/enrichment/photo_evidence.py", "nest/enrichment/evidence.py"):
        heads = [ln for ln in (ROOT / rel).read_text(encoding="utf-8").splitlines()
                 if ln.startswith(("import ", "from "))]
        assert not any("vision" in ln for ln in heads), rel


# --- review round 5: the two writers settle in one pass ------------------------------------------------
def test_a_closed_dispute_gives_the_field_back_to_the_description(repo):
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom.")
    _apply(lid, _rollup(has_bedroom_window=_prop(True, cue="window over the bed")))
    assert "has_bedroom_window" not in repo.get_listing(lid).attributes          # D6: disputed
    assert repo.get_listing(lid).attributes["note_evidence"]["facts"]["has_bedroom_window"]["status"] == "disputed"
    rep = _apply(lid, _rollup(), read_at="2026-10-17T00:00:00Z")                 # the photos say nothing now
    l = repo.get_listing(lid)
    assert l.attributes["has_bedroom_window"] is False
    assert _entry(repo, lid, "has_bedroom_window")["from"] == "listing_text"
    assert rep["refilled"]["has_bedroom_window"][1] is False and not pe.conflicts(l.attributes)
    assert _rescore(repo, lid).blocked is True                                    # the deal-breaker counts again
    assert any("closed" in d.summary for d in _photo_logs(repo, lid))


def test_a_held_elevator_never_hides_a_stated_walkup(repo):
    _seed(repo)
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    assert repo.get_listing(lid).walkup_or_elevator == "unknown"                 # disputed on floor 3
    repo.set_setting("walkup_floor_limit", 3)                                     # now the elevator is held (D19)
    assert _run(df.reapply_photo_records) == [lid]
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "walkup" and _rec(repo, lid)["status"]["walkup_or_elevator"] == "held"
    assert _rescore(repo, lid).blocked is True


def test_a_lower_walkup_limit_takes_back_a_filled_elevator(repo):
    lid = _add(repo, floor=3)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    assert repo.get_listing(lid).walkup_or_elevator == "elevator"
    repo.set_setting("walkup_floor_limit", 3)
    _run(df.reapply_photo_records)
    assert repo.get_listing(lid).walkup_or_elevator == "unknown"
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "held"


def test_a_corrected_floor_moves_d19_at_once(repo):
    lid = _add(repo, floor=3)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    _run(df.correct_fact, lid, "floor", "wrong", "7", seen=df.reading_token(3))
    l = repo.get_listing(lid)
    assert l.floor == 7 and l.walkup_or_elevator == "unknown"
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "held"


@pytest.mark.parametrize("limit", [0, -1])
def test_a_zero_or_negative_limit_holds_every_elevator_like_the_scorer(repo, limit):
    repo.set_setting("walkup_floor_limit", limit)
    lid = _add(repo, floor=2)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    assert _rec(repo, lid)["status"]["walkup_or_elevator"] == "held"


def test_a_retraction_never_restores_a_description_reading_the_text_no_longer_has(repo):
    lid = _add(repo)
    _text(lid, "Laundry in building.")
    _apply(lid, _rollup(laundry=_prop("in_unit")))                                # upgraded over the text
    _text(lid, "No laundry in the building.")                                     # the text changed since
    l = repo.get_listing(lid)
    assert l.laundry == "unknown" and pe.text_dispute(l.attributes, "laundry")["kept"] == "none"
    assert "Laundry in building" not in json.dumps(l.attributes.get("derived") or {})


def test_rejecting_or_rereading_away_a_corroborated_value_keeps_the_description(repo):
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True)))
    _text(lid, "Dishwasher.")
    assert _rec(repo, lid)["status"]["dishwasher"] == "corroborated"
    _run(df.reject_photo_answer, lid, "dishwasher", seen=df.reading_token(True))
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is True and _entry(repo, lid, "dishwasher")["from"] == "listing_text"
    other = _add(repo)
    _apply(other, _rollup(dishwasher=_prop(True)))
    _text(other, "Dishwasher.")
    _apply(other, _rollup(), read_at="2026-10-17T00:00:00Z")
    assert repo.get_listing(other).attributes["dishwasher"] is True
    assert _entry(repo, other, "dishwasher")["from"] == "listing_text"


def test_undo_recomputes_the_photo_side_instead_of_restoring_a_snapshot(repo):
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom.")
    out = _run(df.correct_fact, lid, "has_bedroom_window", "confirm", seen=df.reading_token(False))
    _apply(lid, _rollup(has_bedroom_window=_prop(True)))                          # read after the hand value
    assert _rec(repo, lid)["status"]["has_bedroom_window"] == "locked"
    assert _run(df.undo_fact_correction, lid, "has_bedroom_window", out["at"])["ok"]
    l = repo.get_listing(lid)
    assert "has_bedroom_window" not in l.attributes                               # D6: both unapproved, disagree
    assert _rec(repo, lid)["status"]["has_bedroom_window"] == "disputed"
    assert _rescore(repo, lid).blocked is False


def test_undoing_an_approval_the_photos_no_longer_support_retracts_it(repo):
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True)))
    out = _run(df.confirm_photo_answer, lid, "dishwasher", seen=df.reading_token(True))
    _apply(lid, _rollup(), read_at="2026-10-17T00:00:00Z")                        # the photos stop saying it
    assert _run(df.undo_fact_correction, lid, "dishwasher", out["at"])["ok"]
    l = repo.get_listing(lid)
    assert "dishwasher" not in l.attributes and "dishwasher" not in _rec(repo, lid)["status"]


def test_a_live_capture_through_the_evidence_pass_opens_the_dispute_and_logs_both_steps(repo):
    lid = _add(repo, floor=3)
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    res = _run(df.apply_listing_evidence, lid, "Walk-up building.", True)
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "unknown" and pe.text_dispute(l.attributes, "walkup_or_elevator")
    assert res["photo"]["conflicts_new"] and res["wrote"]
    assert any("disagreement" in d.summary for d in _photo_logs(repo, lid))


def test_the_one_time_pass_counts_what_the_photo_pass_moved(repo):
    lid = _add(repo, floor=3, notes="Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    for key in (df.G15_3_MARKER, df.G16_MARKER):
        repo.set_setting(key, True)
    rep = _run(df.run_g18_migration, True)
    assert rep["changed"] >= 1 and repo.get_settings()[df.G18_RESCORE_PENDING] is True
    log = [d for d in repo.list_decisions() if d.event_type == "migration" and d.summary.startswith("G18")][0]
    assert any(k.startswith("photos:") for k in log.payload["per_listing"][str(lid)])


def test_the_rollback_tool_never_restores_a_rejected_photo_value(repo):
    lid = _add(repo)
    _apply(lid, _rollup(laundry=_prop("in_building")))
    _text(lid, "Washer/dryer in unit.")                                           # the text upgrades it
    assert repo.get_listing(lid).laundry == "in_unit"
    assert _entry(repo, lid, "laundry")["supersedes"]["from"] == "photos"
    _run(df.reject_photo_answer, lid, "laundry", seen=df.reading_token("in_building"))
    _run(df.retract_note_evidence, None, False)
    assert repo.get_listing(lid).laundry == "unknown"


def test_a_proposal_of_unknown_kind_is_never_used(repo):
    lid = _add(repo)
    _apply(lid, _rollup(has_bedroom_window={"value": False, "reason": "x", "media_ids": [11], "cues": []}))
    assert "has_bedroom_window" not in repo.get_listing(lid).attributes
    assert "has_bedroom_window" not in _rec(repo, lid)["status"]


def test_a_dispute_keeps_its_description_entry_and_a_second_pass_writes_nothing(repo):
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    conn = db.connect()
    try:
        before = conn.total_changes
        df.apply_photo_evidence(conn, lid, None)
        assert conn.total_changes == before
        conn.commit()
    finally:
        conn.close()
    c = pe.text_dispute(repo.get_listing(lid).attributes, "walkup_or_elevator")
    assert c["text_entry"]["from"] == "listing_text"


# --- what a person reads, and the $0 paths ------------------------------------------------------------
def test_a_disputed_deal_breaker_says_the_photos_and_the_description_disagree(repo):
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom.")
    _apply(lid, _rollup(has_bedroom_window=_prop(True)))
    s = _rescore(repo, lid)
    assert s.blocked is False
    assert _dim(s, "no_bedroom_window")["detail"] == ("The photos and the description disagree about bedroom "
                                                      "window — see What the photos answer.")
    assert "photo_conflict_has_bedroom_window" in _codes(s)


def test_a_photo_value_is_labelled_the_same_on_every_surface(repo):
    from nest.enrichment import evidence
    from nest.web import chips
    lid = _add(repo)
    _apply(lid, _rollup(dishwasher=_prop(True, cue="dishwasher panel left of the sink")))
    l = repo.get_listing(lid)
    ev = evidence.evidence(l, "dishwasher")
    assert ev["kind"] == evidence.PHOTO and ev["label"] == "from photos: dishwasher panel left of the sink"
    assert evidence.reason_tag(l, "dishwasher") == "seen in the photos"                # Top Picks
    assert chips.quiet_tag(ev) == ("from the photos", "from photos: dishwasher panel left of the sink")
    assert evidence.cell_source(l, ("dishwasher",))[0] == "from photos"                 # Compare


def test_no_photo_answer_path_ever_calls_a_provider(repo, monkeypatch, tmp_path):
    from nest.vision import provider as vprov

    def boom(*a, **k):
        raise AssertionError("a provider was called")
    for name in ("complete_vision", "complete_text"):
        for cls in (vprov.OpenAIVisionProvider, vprov.NullVisionProvider):
            if hasattr(cls, name):
                monkeypatch.setattr(cls, name, boom)
    monkeypatch.setattr(vprov, "get_vision_provider", boom)
    monkeypatch.setattr(pa, "analyze_listing", boom)
    _seed(repo)
    lid = _add(repo, floor=3, notes="Walk-up building.")
    (m1,) = _gallery(repo, tmp_path, lid, 1)
    _reading(lid, m1, _photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present"}))
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator"), dishwasher=_prop(True)))
    services.apply_evidence(repo, lid)                                # capture / hub pull path
    _run(df.reapply_photo_records)                                    # a Preferences change
    out = pa.apply_all(repo)                                          # the maker's $0 apply
    assert out["listings"] == 1 and not out["errors"]
    for key in (df.G15_3_MARKER, df.G16_MARKER):
        repo.set_setting(key, True)
    _run(df.run_g18_migration, True)                                  # start-up / deploy
    _run(df.reject_photo_answer, lid, "dishwasher", seen=df.reading_token(True))
    assert not [d for d in repo.list_decisions() if d.event_type == "outbound_vision"]


# --- review round 6: the settle step touches only what the photo pass touched --------------------------
def _amenities(lid, slugs):
    conn = db.connect()
    a = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
    a["amenities"] = list(slugs)
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(a), lid))
    conn.commit()
    conn.close()
    _run(df.apply_listing_evidence, lid)


def test_an_unrelated_verdict_never_rereads_the_rest_of_the_description(repo):
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom. Dishwasher.")
    _apply(lid, _rollup(dishwasher=_prop(True), laundry=_prop("in_building")))
    assert _rescore(repo, lid).blocked is True
    _run(df.retract_note_evidence, None, False)                      # the rollback tool
    l = repo.get_listing(lid)
    assert "has_bedroom_window" not in l.attributes and l.attributes["dishwasher"] is True   # photos re-applied
    assert _entry(repo, lid, "dishwasher")["from"] == "photos"
    _run(df.reject_photo_answer, lid, "laundry", seen=df.reading_token("in_building"))
    assert "has_bedroom_window" not in repo.get_listing(lid).attributes   # not re-read as a side effect
    assert _rescore(repo, lid).blocked is False


def test_letting_go_of_in_unit_over_an_amenity_gives_the_description_its_upgrade(repo):
    lid = _add(repo)
    _amenities(lid, ["laundry"])
    assert repo.get_listing(lid).laundry == "in_building"
    _apply(lid, _rollup(laundry=_prop("in_unit")))
    _text(lid, "Washer/dryer in unit.")
    _run(df.reject_photo_answer, lid, "laundry", seen=df.reading_token("in_unit"))
    l = repo.get_listing(lid)
    assert l.laundry == "in_unit" and _entry(repo, lid, "laundry")["from"] == "listing_text"


def test_the_description_keeps_its_conflict_with_the_amenity_list_after_the_photos_let_go(repo):
    _seed(repo)
    lid = _add(repo)
    _amenities(lid, ["laundry"])
    _apply(lid, _rollup(laundry=_prop("in_unit")))
    _run(df.apply_listing_evidence, lid, "No laundry in the building.", True)
    l = repo.get_listing(lid)
    assert l.laundry == "in_building" and _entry(repo, lid, "laundry")["from"] == "amenities"
    assert l.attributes["note_evidence"]["facts"]["laundry"]["status"] == "conflict"
    assert "text_conflict_laundry" in _codes(_rescore(repo, lid))


def test_the_description_panel_status_follows_when_a_dispute_closes(repo):
    lid = _add(repo)
    _text(lid, "No dishwasher.")
    _apply(lid, _rollup(dishwasher=_prop(True)))
    assert repo.get_listing(lid).attributes["note_evidence"]["facts"]["dishwasher"]["status"] == "disputed"
    _apply(lid, _rollup(dishwasher=_prop(False)), read_at="2026-10-17T00:00:00Z")    # the photos come round
    l = repo.get_listing(lid)
    assert l.attributes["dishwasher"] is False and not pe.conflicts(l.attributes)
    assert l.attributes["note_evidence"]["facts"]["dishwasher"]["status"] in ("applied", "agrees")


def test_undo_refreshes_a_stale_description_entry_before_the_photos_compare(repo):
    lid = _add(repo)
    _text(lid, "Dishwasher.")
    _apply(lid, _rollup(dishwasher=_prop(True)))
    assert _rec(repo, lid)["status"]["dishwasher"] == "corroborated"
    out = _run(df.correct_fact, lid, "dishwasher", "unknown", seen=df.reading_token(True))
    _text(lid, "No dishwasher.")                                     # a recapture says otherwise
    assert _run(df.undo_fact_correction, lid, "dishwasher", out["at"])["ok"]
    l = repo.get_listing(lid)
    assert "dishwasher" not in l.attributes                          # D6 on what the description says NOW
    assert pe.text_dispute(l.attributes, "dishwasher")["kept"] is False


def test_the_description_panel_says_a_disputed_reading_is_not_used(repo):
    from nest.web import facts_view
    lid = _add(repo, floor=3)
    _text(lid, "Walk-up building.")
    _apply(lid, _rollup(walkup_or_elevator=_prop("elevator")))
    conn = db.connect()
    try:
        panel = facts_view.panel(conn, repo.get_listing(lid), False)
    finally:
        conn.close()
    row = next(r for r in panel["rows"] if r["target"] == "walkup_or_elevator")
    assert "the photos say otherwise" in row["status_text"]


def test_the_rollback_tool_lets_the_photos_fill_what_it_cleared(repo):
    lid = _add(repo)
    _text(lid, "Dishwasher.")
    _apply(lid, _rollup(dishwasher=_prop(True)))
    assert _entry(repo, lid, "dishwasher")["from"] == "listing_text"
    _run(df.retract_note_evidence, None, False)
    assert _entry(repo, lid, "dishwasher")["from"] == "photos"


def test_a_failed_rescore_is_reported_apart_and_queued(repo, tmp_path, monkeypatch):
    lid = _add(repo)
    (m1,) = _gallery(repo, tmp_path, lid, 1)
    _reading(lid, m1, _photo("unit_room", "kitchen", {"room_in_full": "most_of_room", "dishwasher": "present"}))

    def broken(*a, **k):
        raise RuntimeError("scorer down")
    monkeypatch.setattr(services, "score_and_store", broken)
    out = pa.apply_all(repo)
    assert repo.get_listing(lid).attributes["dishwasher"] is True and not out["errors"]
    assert out["rescore_failed"][0]["listing_id"] == lid
    assert repo.get_settings()[df.G18_RESCORE_PENDING] is True
    _text_, err = pa.run_note(out)
    assert "could not be refreshed" in err and "fields are saved" in err


# --- review round 7 ------------------------------------------------------------------------------------
@pytest.mark.parametrize("then_reject", [False, True])
def test_after_the_rollback_a_held_answer_never_rereads_the_description(repo, then_reject):
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom. Dishwasher.")
    _run(df.retract_note_evidence, None, False)                      # the rollback tool
    assert _rescore(repo, lid).blocked is False
    _apply(lid, _rollup(has_bedroom_window=_prop(False, "hold")))      # held: it moves nothing (D5)
    if then_reject:
        _run(df.reject_photo_answer, lid, "has_bedroom_window", seen=df.reading_token(False))
    assert "has_bedroom_window" not in repo.get_listing(lid).attributes
    assert _rescore(repo, lid).blocked is False


def test_undo_refreshes_from_the_current_description_even_without_photos(repo):
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom.")
    out = _run(df.correct_fact, lid, "has_bedroom_window", "unknown", seen=df.reading_token(False))
    _text(lid, "Bright one-bedroom with a dishwasher.")               # a recapture drops the claim
    res = _run(df.undo_fact_correction, lid, "has_bedroom_window", out["at"])
    assert res["ok"] and res["moved"] and res["restored"] is False and res["value"] is None
    assert "has_bedroom_window" not in repo.get_listing(lid).attributes
    assert _rescore(repo, lid).blocked is False                       # never the stale deal-breaker


def test_the_facts_undo_toast_says_when_the_sources_moved_the_field(repo):
    from starlette.testclient import TestClient
    from nest.web.app import app
    _seed(repo)
    lid = _add(repo)
    _text(lid, "Windowless bedroom.")
    out = _run(df.correct_fact, lid, "has_bedroom_window", "unknown", seen=df.reading_token(False))
    _text(lid, "Bright one-bedroom with a dishwasher.")
    with TestClient(app) as c:
        r = c.post(f"/listings/{lid}/facts/undo", data={"target": "has_bedroom_window", "at": out["at"]},
                   headers={"Accept": "text/html"})
    assert "what they say now differs from the earlier value" in r.text
    assert "the earlier value and its source are back" not in r.text


def test_an_amenity_value_the_photos_shadowed_comes_back_when_they_let_go(repo):
    lid = _add(repo)
    _apply(lid, _rollup(laundry=_prop("in_unit")))
    _amenities(lid, ["laundry"])                                      # never stored: in-unit is more specific
    assert repo.get_listing(lid).laundry == "in_unit"
    _run(df.reject_photo_answer, lid, "laundry", seen=df.reading_token("in_unit"))
    l = repo.get_listing(lid)
    assert l.laundry == "in_building" and _entry(repo, lid, "laundry")["from"] == "amenities"
