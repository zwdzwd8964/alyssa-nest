"""G18 S4 — the write path: what the description states reaches the scored fields (§3.6).

Load-bearing (I2/I5/I6/I7): every value written from the text carries its quote and rule under
attributes['derived']; the source-strength ladder (human > page field / amenity / StreetEasy row >
map estimate > text) holds in every writer; a G18 write is a compare-and-swap (the currency rule);
a hand-set value is never touched by ANY writer — a disagreeing source becomes a suggestion;
conflicts are visible (note_evidence.conflicts + a zero-weight flag); decision_log records every
change; a run that changes nothing writes nothing; no LLM call is ever made here.
"""
import importlib.util
import json
import re
from pathlib import Path

import pytest

from nest import config, data_foundation as df, db, services
from nest.enrichment import note_evidence as ne
from nest.models import Listing, utcnow_iso
from nest.seed import default_preferences
from nest.sources import se_detail

# A purely numeric unit: it implies no floor (D25), so the "6th floor" texts below are not disputed.
URL = "https://streeteasy.com/building/100-ingest-street-new_york/406"
ROOT = Path(__file__).resolve().parents[1]
TIMES_SQ = (40.7557, -73.9870)                  # a Manhattan pin a few blocks from Times Sq


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3500)


def _parse(description=None, amenities=(), transit_feet=None, lat=None, lng=None, rent=3000.0, **extra):
    def parse(html, url):
        clean = (url or "").split("?")[0]
        address = "100 Ingest Street #406"
        out = {"url": clean, "address": address, "unit": se_detail.normalize_unit(clean, address),
               "neighborhood": "Chelsea", "bedrooms": 1, "rent": rent, "amenities": list(amenities),
               "description": description, "lat": lat, "lng": lng, "source": "streeteasy",
               "capture_kind": "detail", "_parse_status": "parsed",
               "_blocks": {"property_history": [], "media": [], "conflicts": [],
                           "transit": ([{"station": "Ingest Av", "lines": "A, C", "distance_text": "",
                                         "distance_feet": transit_feet}] if transit_feet else [])}}
        out.update(extra)
        return out
    return parse


def _capture(repo, monkeypatch, url=URL, **kw):
    """A LIVE detail capture through the real route (services.ingest_capture)."""
    monkeypatch.setattr(se_detail, "parse_detail", _parse(**kw))
    assert services.ingest_capture(repo, url, "t", "detail", "<html></html>")["ok"]
    return repo.get_listing_by_url(url)


def _replay(monkeypatch, url=URL, **kw):
    """The archive backfill's replay of an OLD page (live=False)."""
    monkeypatch.setattr(se_detail, "parse_detail", _parse(**kw))
    conn = db.connect()
    try:
        res = df.ingest_detail(conn, url, "<html></html>")
        conn.commit()
        return res
    finally:
        conn.close()


def _add(repo, **kw):
    kw.setdefault("source", "streeteasy")
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    return l.id


def _run(fn, *a, **kw):
    conn = db.connect()
    try:
        out = fn(conn, *a, **kw)
        conn.commit()
        return out
    finally:
        conn.close()


def _link(lid, url, address, lat=None, lng=None, stations=()):
    conn = db.connect()
    try:
        bid, uid = df.ensure_building_unit(conn, url, address, lat=lat, lng=lng)
        conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (uid, lid))
        for name, lines, feet in stations:
            conn.execute("INSERT INTO transit_proximity (building_id, lines, station, distance_text, "
                         "distance_feet, created_at) VALUES (?,?,?,?,?,?)",
                         (bid, lines, name, "", feet, utcnow_iso()))
        conn.commit()
        return bid, uid
    finally:
        conn.close()


def _lock(lid, target, value, column=True):
    """What the correction route (S7) stores: the value + {from: human, ...} provenance."""
    conn = db.connect()
    try:
        attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
        attrs.setdefault("derived", {})[target] = {"from": "human", "value": value, "verdict": "confirm",
                                                   "prior": None, "at": utcnow_iso()}
        if column:
            stored = value if value is not None else df._UNKNOWN_COLUMN.get(target)
            conn.execute(f"UPDATE listings SET {target} = ?, attributes = ? WHERE id = ?",
                         (df._column_value(target, stored), json.dumps(attrs), lid))
        else:
            if value is None:
                attrs.pop(target, None)
            else:
                attrs[target] = value
            conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
        conn.commit()
    finally:
        conn.close()


def _entry(listing, target):
    return (listing.attributes.get("derived") or {}).get(target)


def _ne(listing):
    return listing.attributes.get("note_evidence") or {}


def _note_logs(repo, lid=None):
    return [d for d in repo.list_decisions() if d.event_type == df.NOTE_EVENT
            and (lid is None or d.listing_id == lid)]


def _dim(score, key):
    return next(d for d in score.breakdown if d["key"] == key)


def _codes(score):
    return {f["code"] for f in score.flags}


# --- fill: a live capture reads its own description ------------------------------------------
def test_live_capture_fills_unknowns_with_quoted_provenance(repo, monkeypatch):
    _seed(repo)
    text = "6th floor walk up. No elevator. Cats allowed. Bright and sunny."
    l = _capture(repo, monkeypatch, description=text)
    assert l.walkup_or_elevator == "walkup" and l.floor == 6
    assert l.attributes["cat_friendly"] is True and l.attributes["good_light"] is True
    e = _entry(l, "floor")
    assert e["from"] == "listing_text" and e["rule"] == "floor.ordinal" and e["method"] == "rule"
    assert e["quote"] == text[e["span"][0]:e["span"][1]] and "6th floor" in e["quote"]
    assert e["rules_version"] == ne.RULES_VERSION and e["text_hash"] == ne.text_hash(text)
    assert e["value"] == 6 and e["supersedes"] is None
    rec = _ne(l)
    assert rec["text"] == text and rec["source_field"] == "description" and rec["live"] is True
    # S6: a live capture asks for the LLM reading after its commit; the suite has no key, so the
    # row reads 'unavailable' (with a key it reads 'owed' and the badge 'LLM pending').
    assert rec["snapshot_id"] and rec["captured_at"] and rec["llm"]["status"] == "unavailable"
    assert rec["facts"]["floor"]["status"] == "applied" and rec["facts"]["floor"]["badge"] == "LLM unavailable"
    s = repo.latest_score(l.id)
    assert s.blocked is True                                       # 6th-floor walk-up (D13)
    logs = _note_logs(repo, l.id)
    assert len(logs) == 1 and logs[0].payload["changes"]["floor"] == [None, 6, "rule", "floor.ordinal"]


def test_typed_values_bool_columns_store_integers(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="No broker fee. Rent stabilized lease.")
    conn = db.connect()
    row = conn.execute("SELECT typeof(is_no_fee), is_no_fee, typeof(is_rent_stabilized), "
                       "tenant_broker_fee FROM listings WHERE id = ?", (l.id,)).fetchone()
    conn.close()
    assert tuple(row) == ("integer", 1, "integer", 0.0)
    assert l.is_no_fee is True and l.is_rent_stabilized is True
    assert _entry(l, "is_rent_stabilized")["label"] == ne.LABEL_RENT_STAB


# --- refresh / retract when the text changes ----------------------------------------------------
def test_refresh_and_retract_follow_the_text(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="Walk-up building. Cats allowed.")
    assert l.walkup_or_elevator == "walkup" and l.attributes["cat_friendly"] is True
    l = _capture(repo, monkeypatch, description="Cats allowed.")
    assert l.walkup_or_elevator == "unknown" and "walkup_or_elevator" not in l.attributes["derived"]
    assert l.attributes["cat_friendly"] is True
    retract = [d for d in _note_logs(repo, l.id) if "walkup_or_elevator" in d.payload["changes"]][0]
    assert retract.payload["changes"]["walkup_or_elevator"][:3] == ["walkup", "unknown", "retract"]
    l = _capture(repo, monkeypatch, description="No pets.")
    assert l.attributes["cat_friendly"] is False and _entry(l, "cat_friendly")["rule"] == "pets.no"


def test_replay_never_overrides_a_live_read_text(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="Elevator building.")
    assert l.walkup_or_elevator == "elevator"
    _replay(monkeypatch, description="Walk-up. No elevator.")
    l = repo.get_listing(l.id)
    assert l.walkup_or_elevator == "elevator" and _ne(l)["text"] == "Elevator building."
    # a listing with no recorded text yet: the replay's own description IS read
    res = _replay(monkeypatch, url="https://streeteasy.com/building/9-other-street-new_york/2",
                  description="Walk-up. No elevator.")
    other = repo.get_listing(res["listing_id"])
    assert other.walkup_or_elevator == "walkup" and _ne(other)["live"] is False
    assert not _note_logs(repo, other.id)                          # replays are not live: no per-listing log


# --- the currency rule --------------------------------------------------------------------------
def test_currency_rule_a_value_changed_since_is_kept(repo, monkeypatch):
    _seed(repo)
    l = _capture(repo, monkeypatch, description="No broker fee!")
    assert l.tenant_broker_fee == 0.0
    l.tenant_broker_fee = 2500.0                                   # another writer (an edit) changed it
    repo.update_listing(l)
    rep = _run(df.apply_note_evidence, l.id)
    l = repo.get_listing(l.id)
    assert l.tenant_broker_fee == 2500.0 and "tenant_broker_fee" not in rep["changes"]
    assert "tenant_broker_fee" not in l.attributes["derived"]
    assert any(e.get("value") == 0.0 for e in _ne(l)["superseded"])
    c = [c for c in _ne(l)["conflicts"] if c["target"] == "tenant_broker_fee"][0]
    assert c["kind"] == "changed_since" and c["text"] == 0.0 and c["kept"] == 2500.0


def test_a_newer_structured_fee_stands_and_the_text_becomes_a_conflict(repo, monkeypatch):
    _seed(repo)
    l = _capture(repo, monkeypatch, description="No broker fee!")
    assert l.tenant_broker_fee == 0.0 and l.is_no_fee is True
    l = _capture(repo, monkeypatch, description="No broker fee!", tenant_broker_fee=3000.0, is_no_fee=False)
    assert l.tenant_broker_fee == 3000.0 and l.is_no_fee is False   # the page's own field outranks the text
    e = _entry(l, "tenant_broker_fee")
    assert e["from"] == "structured" and e["supersedes"]["from"] == "listing_text"
    kinds = {c["target"]: c["kind"] for c in _ne(l)["conflicts"]}
    assert kinds == {"tenant_broker_fee": "structured", "is_no_fee": "structured"}
    s = repo.latest_score(l.id)
    assert {"text_conflict_tenant_broker_fee", "text_conflict_is_no_fee"} <= _codes(s)
    assert _dim(s, "no_broker_fee")["state"] == "bad"             # the structured 3000 is what scores
    # a second capture of the same page changes nothing
    before = repo.get_listing(l.id)
    _capture(repo, monkeypatch, description="No broker fee!", tenant_broker_fee=3000.0, is_no_fee=False)
    after = repo.get_listing(l.id)
    assert after.attributes["derived"] == before.attributes["derived"]
    assert after.attributes["note_evidence"] == before.attributes["note_evidence"]


# --- the human lock in EVERY writer --------------------------------------------------------------
def test_human_lock_survives_a_recapture_through_every_writer(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="Quiet street.")
    _lock(l.id, "walkup_or_elevator", "walkup")
    _lock(l.id, "laundry", None)                                    # explicit 'unknown' by hand
    _lock(l.id, "floor", 2)
    _lock(l.id, "tenant_broker_fee", None)
    _lock(l.id, "subway_walk_min", 12, column=False)
    _lock(l.id, "dishwasher", None, column=False)
    l = _capture(repo, monkeypatch, amenities=["elevator", "washer_dryer", "dishwasher"], transit_feet=500,
                 floor=9, tenant_broker_fee=3000.0,
                 description="Elevator building. 3rd floor apartment. In-unit washer/dryer.")
    assert l.walkup_or_elevator == "walkup" and l.laundry == "unknown" and l.floor == 2
    assert l.tenant_broker_fee is None
    assert l.attributes["subway_walk_min"] == 12 and "dishwasher" not in l.attributes
    for t in ("walkup_or_elevator", "laundry", "floor", "tenant_broker_fee", "subway_walk_min", "dishwasher"):
        assert _entry(l, t)["from"] == "human", t
    seen = {(s["field"], s["from"]) for s in l.attributes["lock_suggestions"]}
    assert ("walkup_or_elevator", "amenities") in seen and ("laundry", "amenities") in seen
    assert ("floor", "detail page") in seen and ("tenant_broker_fee", "detail page") in seen
    assert ("subway_walk_min", "transit_proximity") in seen and ("dishwasher", "amenities") in seen
    assert ("floor", "listing_text") in seen                        # the text's 3rd floor too
    assert _ne(l)["facts"]["walkup_or_elevator"]["status"] == "locked"
    # idempotent: a second identical capture records nothing new
    n = len(l.attributes["lock_suggestions"])
    l = _capture(repo, monkeypatch, amenities=["elevator", "washer_dryer", "dishwasher"], transit_feet=500,
                 floor=9, tenant_broker_fee=3000.0,
                 description="Elevator building. 3rd floor apartment. In-unit washer/dryer.")
    assert len(l.attributes["lock_suggestions"]) == n


def test_human_lock_holds_in_the_search_card_merge():
    from nest.services import _merge_capture
    existing = Listing(id=1, rent=3000.0, source="streeteasy", is_no_fee=None,
                       attributes={"derived": {"is_no_fee": {"from": "human", "value": None},
                                               "rent": {"from": "human", "value": 3000.0}}})
    merged, changed, changes, _ = _merge_capture(existing, {"is_no_fee": True, "rent": 2800.0},
                                                 newest_wins=True, rent_locked=False)
    assert merged.is_no_fee is None and merged.rent == 3000.0 and changes == []
    assert {s["field"] for s in merged.attributes["lock_suggestions"]} == {"is_no_fee", "rent"}


# --- the map estimate and StreetEasy's own row ----------------------------------------------------
def test_map_estimate_then_a_streeteasy_row_replaces_it(repo):
    lid = _add(repo, address="1 Map Street #2", url="https://streeteasy.com/building/1-map-street-new_york/2",
               rent=3000, attributes={"lat": TIMES_SQ[0], "lng": TIMES_SQ[1]})
    bid, _ = _link(lid, "https://streeteasy.com/building/1-map-street-new_york/2", "1 Map Street #2")
    res = _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    e = _entry(l, "subway_walk_min")
    assert e["from"] == "mta_stations" and e["estimate"] is True and e["label"].startswith("est. from map distance")
    assert l.attributes["subway_walk_min"] == e["value"] and l.nearest_subway and l.subway_lines
    assert res["changes"]["subway_walk_min"][2] == "mta_stations"
    assert _run(df.apply_mta_estimate, lid) == {}                   # idempotent
    # StreetEasy's own station row appears: it replaces the estimate (old entry kept flat)
    conn = db.connect()
    conn.execute("INSERT INTO transit_proximity (building_id, lines, station, distance_text, distance_feet, "
                 "created_at) VALUES (?,?,?,?,?,?)", (bid, "Q", "SE Station", "", 2200, utcnow_iso()))
    conn.commit()
    conn.close()
    assert "subway_walk_min" in _run(df.apply_derived_signals, lid)
    l = repo.get_listing(lid)
    e = _entry(l, "subway_walk_min")
    assert e["from"] == "transit_proximity" and l.attributes["subway_walk_min"] == 11
    assert e["supersedes"]["from"] == "mta_stations" and "supersedes" not in e["supersedes"]
    assert l.nearest_subway == "SE Station" and l.subway_lines == "Q"
    assert _run(df.apply_derived_signals, lid) == [] and _run(df.apply_mta_estimate, lid) == {}


def test_no_map_estimate_outside_the_five_boroughs(repo):
    lid = _add(repo, address="1 Hudson Street", url="https://streeteasy.com/building/1-hudson-street-jersey_city/2",
               neighborhood="Jersey City", rent=3000, attributes={"lat": 40.7163, "lng": -74.0336})
    _run(df.apply_listing_evidence, lid)
    assert "subway_walk_min" not in repo.get_listing(lid).attributes


def test_text_minutes_fill_only_a_listing_without_coordinates(repo):
    text = "7-minute walk to the Briarwood E & F trains."
    lid = _add(repo, address="2 Text Street", rent=3000, notes=text)
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.attributes["subway_walk_min"] == 7 and _entry(l, "subway_walk_min")["from"] == "listing_text"
    # coordinates arrive: the map estimate outranks the landlord's minutes (§3.7), text kept flat
    l.attributes["lat"], l.attributes["lng"] = TIMES_SQ
    repo.update_listing(l)
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    e = _entry(l, "subway_walk_min")
    assert e["from"] == "mta_stations" and e["supersedes"]["from"] == "listing_text"
    assert _ne(l)["facts"]["subway_walk_min"]["status"] == "outranked"
    # a listing WITH coordinates never takes the text's minutes
    lid2 = _add(repo, address="3 Text Street", rent=3000, notes=text,
                attributes={"lat": 40.70, "lng": -73.80})
    _run(df.apply_listing_evidence, lid2)
    assert _entry(repo.get_listing(lid2), "subway_walk_min") is None or \
        _entry(repo.get_listing(lid2), "subway_walk_min")["from"] != "listing_text"


# --- D5 upgrade, supersedes and retraction ---------------------------------------------------------
def test_laundry_upgrade_then_retract_restores_the_amenity_value(repo, monkeypatch):
    l = _capture(repo, monkeypatch, amenities=["laundry"], description="In-unit washer and dryer.")
    e = _entry(l, "laundry")
    assert l.laundry == "in_unit" and e["from"] == "listing_text"
    assert e["supersedes"] == {"from": "amenities", "evidence": "laundry", "value": "in_building"}
    assert _run(df.apply_derived_signals, l.id) == []               # the upgrade is stable
    l = _capture(repo, monkeypatch, amenities=["laundry"], description="Quiet street.")
    assert l.laundry == "in_building"
    assert _entry(l, "laundry") == {"from": "amenities", "evidence": "laundry", "value": "in_building"}


def test_a_derived_value_the_text_contradicts_is_kept_and_flagged_at_zero_weight(repo, monkeypatch):
    _seed(repo)
    l = _capture(repo, monkeypatch, amenities=["elevator"], description="Walk-up building, no elevator.")
    assert l.walkup_or_elevator == "elevator" and _entry(l, "walkup_or_elevator")["from"] == "amenities"
    c = _ne(l)["conflicts"][0]
    assert (c["target"], c["kind"], c["text"], c["kept"]) == ("walkup_or_elevator", "derived", "walkup", "elevator")
    s = repo.latest_score(l.id)
    flag = next(f for f in s.flags if f["code"] == "text_conflict_walkup_or_elevator")
    assert flag["level"] == "warn" and "the listing text says walk-up" in flag["message"]
    # zero weight: the fit equals the same listing scored without the open conflict
    bare = repo.get_listing(l.id)
    bare.attributes["note_evidence"]["conflicts"] = []
    assert services.score_and_store(repo, bare, log=False).total == s.total
    assert _dim(s, "elevator")["state"] == "good"


def test_an_intake_value_without_provenance_is_kept_and_audited(repo, tmp_path):
    lid = _add(repo, address="4 Intake Street", rent=3000, laundry="in_building",
               notes="Laundry located 2 blocks away.")
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.laundry == "in_building"
    c = _ne(l)["conflicts"][0]
    assert c["kind"] == "intake_no_provenance" and c["text"] == "none"
    conn = db.connect()
    rows = df.audit_note_conflicts(conn)
    conn.close()
    assert [(r["listing_id"], r["target"], r["kept"], r["text"]) for r in rows] == \
        [(lid, "laundry", "in_building", "none")]
    before = Path(config.DB_PATH).read_bytes()
    assert _script("audit_note_evidence").main([str(config.DB_PATH)]) == 0
    assert Path(config.DB_PATH).read_bytes() == before                # read-only


def test_market_and_display_targets_follow_their_own_rules(repo):
    lid = _add(repo, address="5 Fees Street", rent=3000,
               notes="$300 refundable move-in deposit. Heat and hot water included.",
               utilities_included="Tenant pays electric",
               attributes={"other_move_in_fees": [{"label": "Move-in deposit", "amount": 250.0,
                                                   "refundable": True}]})
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.utilities_included == "Tenant pays electric"           # free text is never overwritten
    assert l.attributes["other_move_in_fees"][0]["amount"] == 250.0  # never appended / replaced
    assert {c["target"] for c in _ne(l)["conflicts"]} == {"other_move_in_fees"}
    assert "text_conflict_other_move_in_fees" not in {f["code"] for f in __import__(
        "nest.scoring.weighted_rule_scorer", fromlist=["x"])._text_conflict_flags(l)}


# --- deposits ----------------------------------------------------------------------------------------
def test_deposit_in_months_is_recomputed_when_the_rent_changes(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="One month security deposit.")
    e = _entry(l, "security_deposit")
    assert l.security_deposit == 3000.0 and e["months"] == 1.0 and e["rent_at"] == 3000.0
    l = _capture(repo, monkeypatch, description="One month security deposit.", rent=3200.0)
    assert l.rent == 3200.0 and l.security_deposit == 3200.0
    assert _entry(l, "security_deposit")["rent_at"] == 3200.0


def test_months_without_a_known_rent_write_nothing(repo):
    lid = _add(repo, address="6 Deposit Street", rent=0, notes="One month security deposit.")
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.security_deposit is None and _ne(l)["facts"]["security_deposit"]["status"] == "no_rent"


# --- the LLM half's hand-in (S6): reconciled, never called here --------------------------------------
def _llm_fact(text, target, value, quote, status="accepted"):
    a = text.index(quote)
    return ne.LLMFact(target=target, raw_value=str(value), value=value, scope="building", quote=quote,
                      status=status, span=(a, a + len(quote)), segment=quote)


def test_an_llm_veto_retracts_the_rule_value_and_reads_ambiguous(repo, monkeypatch):
    _seed(repo)
    text = "Walk-up building. Cats allowed."
    l = _capture(repo, monkeypatch, description=text)
    assert l.walkup_or_elevator == "walkup"
    # the LLM's raw output, gated HERE: its 'elevator' fails only polarity -> a dissent, which still vetoes
    raw = {"facts": [{"target": "walkup_or_elevator", "value": "elevator", "scope": "building",
                      "quote": "Walk-up building."},
                     {"target": "cat_friendly", "value": "true", "scope": "building", "quote": "Cats allowed."}]}
    rep = _run(df.apply_note_evidence, l.id, llm={"status": "read", "model": "m-test", "raw": raw})
    assert rep["llm_status"] == "read" and rep["changes"]["walkup_or_elevator"][2] == "retract"
    l = repo.get_listing(l.id)
    assert l.walkup_or_elevator == "unknown"
    assert _entry(l, "cat_friendly")["method"] == "rule+llm" and _entry(l, "cat_friendly")["model"] == "m-test"
    assert _entry(l, "cat_friendly")["prompt_version"] == ne.PROMPT_VERSION
    c = _ne(l)["conflicts"][0]
    assert c["kind"] == "reading" and c["target"] == "walkup_or_elevator"
    s = services.score_and_store(repo, l, log=False)
    assert "text_conflict_walkup_or_elevator" in _codes(s)
    assert _dim(s, "high_walkup")["detail"].startswith("The description is ambiguous about elevator / walk-up")
    # the read state is cached: a later pass with no hand-in re-gates it at $0 and changes nothing
    assert _run(df.apply_note_evidence, l.id)["wrote"] is False


def test_the_llm_setting_off_ignores_the_llm_half(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="Walk-up building.")
    repo.set_setting(df.NOTE_LLM_SETTING, False)
    text = "Walk-up building."
    rep = _run(df.apply_note_evidence, l.id, llm={"status": "read", "raw": {"facts": []},
                                                 "facts": [_llm_fact(text, "walkup_or_elevator", "elevator", text)]})
    assert rep["llm_status"] == "off" and repo.get_listing(l.id).walkup_or_elevator == "walkup"
    assert _ne(repo.get_listing(l.id))["facts"]["walkup_or_elevator"]["badge"] == "LLM unavailable"


def test_an_untyped_value_is_never_written(repo, monkeypatch):
    """§3.4 gate 6, re-checked at write time: a string 'false' on a bool target would score as true."""
    text = "Quiet street. Close to the park."
    l = _capture(repo, monkeypatch, description=text)
    bad = _llm_fact(text, "cat_friendly", "false", "Close to the park.")   # rules silent: an LLM-only read
    rep = _run(df.apply_note_evidence, l.id, llm={"status": "read", "raw": {"facts": []}, "facts": [bad]})
    l = repo.get_listing(l.id)
    assert "cat_friendly" not in l.attributes and "cat_friendly" not in rep["changes"]
    assert _ne(l)["facts"]["cat_friendly"]["status"] == "untyped"


def test_an_llm_result_for_another_text_is_ignored(repo, monkeypatch):
    l = _capture(repo, monkeypatch, description="Walk-up building.")
    stale = {"status": "read", "text_hash": "0" * 64, "raw": {"facts": []},
             "facts": [_llm_fact("Walk-up building.", "walkup_or_elevator", "elevator", "Walk-up building.")]}
    _run(df.apply_note_evidence, l.id, llm=stale)
    assert repo.get_listing(l.id).walkup_or_elevator == "walkup"


def test_v4_an_llm_only_bedroom_window_is_never_written_and_shows_why(repo, monkeypatch):
    """VERIFY V6: the rehearsal's 6 LLM-only bedroom windows were all wrong and each turned the
    no-window deal-breaker into a false "clear". An LLM-only reading is kept as a rejection the
    facts panel shows; the deal-breaker still reads "could not check"; a move-in deposit is not
    the security deposit; a subway count both halves agree on is no dispute."""
    from nest.web import facts_view

    _seed(repo)
    text = ("This bright one-bedroom is filled with natural light. There is a $250 refundable move-in "
            "deposit. Just a 7-minute walk to the E train.")
    l = _capture(repo, monkeypatch, description=text)
    raw = {"facts": [
        {"target": "has_bedroom_window", "value": "true", "scope": "this_unit",
         "quote": "This bright one-bedroom is filled with natural light."},
        {"target": "security_deposit", "value": "$250", "scope": "this_unit",
         "quote": "There is a $250 refundable move-in deposit."},
        {"target": "subway_walk_min", "value": "7", "scope": "nearby",
         "quote": "Just a 7-minute walk to the E train."}]}
    _run(df.apply_note_evidence, l.id, llm={"status": "read", "model": "m-test", "raw": raw})
    l = repo.get_listing(l.id)
    assert "has_bedroom_window" not in l.attributes and "has_bedroom_window" not in l.attributes["derived"]
    assert l.security_deposit is None and "security_deposit" not in l.attributes["derived"]
    rejected = {r["target"]: r for r in _ne(l)["rejected"]}
    assert rejected["has_bedroom_window"]["by"] == "llm"
    assert rejected["has_bedroom_window"]["reason"] == ne.RULE_NEEDED_REASON
    assert rejected["security_deposit"]["reason"] == "the quote is a false friend for this target"
    assert _ne(l)["facts"]["subway_walk_min"]["method"] == "rule+llm"
    assert not [c for c in _ne(l)["conflicts"] if c["target"] == "subway_walk_min"]
    s = services.score_and_store(repo, l, log=False)
    assert _dim(s, "no_bedroom_window")["detail"].startswith("Could not check")
    assert "text_conflict_subway_walk_min" not in _codes(s)
    conn = db.connect()
    try:
        panel = facts_view.panel(conn, l)
    finally:
        conn.close()
    assert any(r["by"] == "AI" and r["reason"] == ne.RULE_NEEDED_REASON for r in panel["rejected"])


# --- the Human's spot-check rulings (D25, D26) ------------------------------------------------------------
def test_d25_a_floor_the_unit_disputes_stays_unknown_with_a_recorded_conflict(repo):
    _seed(repo)
    text = "A 2nd-floor walk-up alcove studio. Cats allowed."
    url = "https://streeteasy.com/building/343-ruling-street-new_york/3a"
    lid = _add(repo, address="343 Ruling Street #3A", url=url, rent=3000, notes=text)
    _link(lid, url, "343 Ruling Street #3A")
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.floor is None and "floor" not in (l.attributes.get("derived") or {})
    assert l.walkup_or_elevator == "walkup" and l.attributes["cat_friendly"] is True   # the rest stands
    [c] = [c for c in _ne(l)["conflicts"] if c["target"] == "floor"]
    assert c["kind"] == "reading" and c["rule_value"] == 2 and c["kept"] is None
    assert c["reason"] == "the description says floor 2, but unit 3A implies floor 3"
    assert _ne(l)["facts"]["floor"]["status"] == "conflict"
    s = services.score_and_store(repo, l, log=False)
    assert "text_conflict_floor" in _codes(s)
    assert "ambiguous about floor" in _dim(s, "high_walkup")["detail"]
    # A floor that a version-1 pass applied before the ruling is retracted by the next pass.
    conn = db.connect()
    try:
        attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
        attrs.setdefault("derived", {})["floor"] = {
            "from": "listing_text", "method": "rule", "rule": "floor.ordinal", "rules_version": 1, "value": 2,
            "quote": "A 2nd-floor walk-up alcove studio.", "text_hash": ne.text_hash(text), "supersedes": None,
            "at": utcnow_iso()}
        conn.execute("UPDATE listings SET floor = 2, attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
        conn.commit()
    finally:
        conn.close()
    rep = _run(df.apply_note_evidence, lid)
    assert rep["changes"]["floor"][:3] == [2, None, "retract"]
    assert repo.get_listing(lid).floor is None and "floor" not in repo.get_listing(lid).attributes["derived"]


def test_d26_several_application_fees_are_stored_as_their_sum(repo):
    text = "Sorry No smoking, No Pets allowed. Coop Application fees: $200. Application Processing Fee, $20."
    lid = _add(repo, address="420 Ruling Street", rent=1900, notes=text)
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.application_fee == 220.0 and l.attributes["cat_friendly"] is False
    e = _entry(l, "application_fee")
    assert e["from"] == "listing_text" and e["label"] == "sum of listed application fees"
    assert e["quote"] == "Coop Application fees: $200. Application Processing Fee, $20."
    assert [i["amount"] for i in e["detail"]["items"]] == [200.0, 20.0]


# --- listing-level gates --------------------------------------------------------------------------------
def test_non_residential_and_other_unit_gates(repo):
    office = _add(repo, address="7 Office Street", rent=3000, notes="Office space for your business, 500 sq ft.")
    _run(df.apply_listing_evidence, office)
    l = repo.get_listing(office)
    assert _ne(l)["skipped"].startswith("non-residential") and not _ne(l)["facts"]
    text = "Apartment #2E is bright and sunny, on the 3rd floor, with a dishwasher. Elevator building."
    lid = _add(repo, address="8 Unit Street #4E", url="https://streeteasy.com/building/8-unit-street-new_york/4e",
               rent=3000, notes=text)
    _link(lid, "https://streeteasy.com/building/8-unit-street-new_york/4e", "8 Unit Street #4E")
    _run(df.apply_listing_evidence, lid)
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "elevator"                        # building-scoped stands
    assert "good_light" not in l.attributes and "dishwasher" not in l.attributes
    assert {r["target"] for r in _ne(l)["rejected"] if "#2E" in r["reason"]} >= {"good_light", "dishwasher"}


def test_excluded_sources_are_never_read(repo):
    manual = _add(repo, address="9 Manual Street", rent=3000, source="manual", notes="Walk-up. No elevator.")
    stub = _add(repo, address="10 Stub Street", rent=3000, notes="[from search] Walk-up. No elevator.")
    for lid in (manual, stub):
        rep = _run(df.apply_listing_evidence, lid)
        assert rep["changes"] == {} and repo.get_listing(lid).walkup_or_elevator == "unknown"
        assert "note_evidence" not in repo.get_listing(lid).attributes


# --- idempotency ----------------------------------------------------------------------------------------
def test_a_second_pass_writes_zero_rows(repo, monkeypatch):
    l = _capture(repo, monkeypatch, amenities=["laundry"], lat=TIMES_SQ[0], lng=TIMES_SQ[1],
                 description="6th floor walk up. No elevator. In-unit washer and dryer. One month security.")
    conn = db.connect()
    try:
        before = conn.total_changes
        res = df.apply_listing_evidence(conn, l.id)
        assert res["changes"] == {} and res["wrote"] is False and conn.total_changes == before
    finally:
        conn.close()


# --- hooks: search card + hub pull -------------------------------------------------------------------------
def test_a_search_card_stub_gets_its_buildings_station_after_the_link(repo, monkeypatch):
    from test_g16 import _card, _page
    _seed(repo)
    l = _capture(repo, monkeypatch, url="https://streeteasy.com/building/100-ingest-street-new_york/4d",
                 transit_feet=1056)
    assert l.attributes["subway_walk_min"] == 5
    services.ingest_capture(repo, "https://streeteasy.com/for-rent/nyc", "s", "search", _page(
        _card("https://streeteasy.com/building/100-ingest-street-new_york/7b", "100 Ingest Street #7B", 2900,
              hood="Chelsea")))
    stub = repo.get_listing_by_url("https://streeteasy.com/building/100-ingest-street-new_york/7b")
    assert stub.attributes.get("subway_walk_min") == 5                # G15.3's gap closed (§3.1)
    assert _entry(stub, "subway_walk_min")["from"] == "transit_proximity"
    assert _dim(repo.latest_score(stub.id), "near_subway")["state"] == "good"      # rescored
    assert _note_logs(repo, stub.id)


def test_a_hub_pull_reads_the_description_with_rules_only(repo, monkeypatch):
    import nest.sources._http as http
    from nest.sources import llm

    def boom(*a, **k):
        raise AssertionError("no LLM call on a hub pull")
    monkeypatch.setattr(llm, "get_provider", boom)
    _seed(repo)
    rec = {"id": 7, "url": "https://streeteasy.com/building/11-hub-street-new_york/3", "address": "11 Hub St #3",
           "rent": 3000.0, "source": "streeteasy", "notes": "6th floor walk up. No elevator.",
           "attributes": {}, "created_at": utcnow_iso()}
    monkeypatch.setattr(http, "get_json", lambda url, headers=None, timeout=12: {"listings": [rec]})
    services.pull_sync(repo, "https://hub.example", 0)
    l = repo.get_listing_by_url(rec["url"])
    assert l.walkup_or_elevator == "walkup" and l.floor == 6
    assert _ne(l)["llm"]["status"] == "not_read"
    assert repo.latest_score(l.id).blocked is True


# --- the one-time pass ---------------------------------------------------------------------------------------
@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path


BACKUP = re.compile(r"^nest\.pre-g18-\d{8}-\d{6}(-\d+)?\.db$")


def _backups(root):
    d = Path(root) / "backups"
    return sorted(p.name for p in d.glob("*.db") if BACKUP.match(p.name)) if d.exists() else []


def _set(repo, key, value=True):
    repo.set_setting(key, value)


def test_one_time_pass_waits_backs_up_logs_once_and_rescores(repo, data_dir):
    _seed(repo)
    lid = _add(repo, address="12 Pass Street", rent=3000, notes="6th floor walk up. No elevator.")
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    _set(repo, df.G15_3_MARKER)
    rep = services.run_g18_startup(repo)                            # G16 not run yet: it WAITS
    assert rep == {"deferred": True, "waiting": ["G16"]}
    assert df.G18_MARKER not in repo.get_settings() and not _backups(data_dir)
    assert not [d for d in repo.list_decisions() if "G18" in d.summary]
    assert repo.get_listing(lid).walkup_or_elevator == "unknown"

    _set(repo, df.G16_MARKER)
    rep = services.run_g18_startup(repo)
    assert len(_backups(data_dir)) == 1 and rep["backup"]["path"].endswith(_backups(data_dir)[0])
    assert repo.get_settings()[df.G18_MARKER] == ne.RULES_VERSION
    logs = [d for d in repo.list_decisions() if d.event_type == "migration" and d.summary.startswith("G18")]
    assert len(logs) == 1 and "G15.3" not in logs[0].summary and "FAILED" not in logs[0].summary
    assert logs[0].payload["per_listing"][str(lid)]["floor"] == [None, 6, "rule", "floor.ordinal"]
    assert "Safety backup first" in logs[0].summary and rep["rescored"] == 1
    assert repo.latest_score(lid).blocked is True
    assert repo.get_settings()[df.G18_RESCORE_PENDING] is False

    assert services.run_g18_startup(repo) == {"gated": True, "changed": 0}   # gated, no new backup
    assert len(_backups(data_dir)) == 1
    _set(repo, df.G18_MARKER, 0)                                    # an older rules version ran
    rep = services.run_g18_startup(repo)
    assert rep["gated"] is False and rep["changed"] == 0 and len(_backups(data_dir)) == 2


def test_one_time_pass_defers_when_the_backup_fails(repo, data_dir, monkeypatch):
    lid = _add(repo, address="13 Pass Street", rent=3000, notes="Walk-up. No elevator.")
    _set(repo, df.G15_3_MARKER)
    _set(repo, df.G16_MARKER)

    def boom(conn, label):
        raise OSError("disk full")
    monkeypatch.setattr(services, "backup_database", boom)
    rep = services.run_g18_startup(repo)
    assert rep["deferred"] is True and rep["stage"] == "backup"
    assert repo.get_listing(lid).walkup_or_elevator == "unknown" and df.G18_MARKER not in repo.get_settings()
    msgs = [d.summary for d in repo.list_decisions() if d.event_type == "migration"]
    assert msgs and msgs[0].startswith("G18 note evidence DEFERRED") and "FAILED" not in msgs[0]


def test_one_time_pass_is_one_transaction(repo, monkeypatch):
    a = _add(repo, address="14 Pass Street", rent=3000, notes="Walk-up. No elevator.")
    b = _add(repo, address="15 Pass Street", rent=3000, notes="Elevator building.")
    _set(repo, df.G15_3_MARKER)
    _set(repo, df.G16_MARKER)
    real = df.apply_note_evidence

    def flaky(conn, lid, *x, **k):
        if lid == b:
            raise RuntimeError("synthetic failure")
        return real(conn, lid, *x, **k)
    monkeypatch.setattr(df, "apply_note_evidence", flaky)
    conn = db.connect()
    with pytest.raises(RuntimeError):
        df.run_g18_migration(conn)
    conn.close()
    assert repo.get_listing(a).walkup_or_elevator == "unknown"        # rolled back with b
    assert df.G18_MARKER not in repo.get_settings()


def test_lifespan_runs_g18_after_g16_and_never_calls_an_llm(repo, monkeypatch):
    from starlette.testclient import TestClient

    from nest.sources import llm
    from nest.web.app import app

    def boom(*a, **k):
        raise AssertionError("no LLM call at start-up")
    monkeypatch.setattr(llm, "get_provider", boom)
    _seed(repo)
    lid = _add(repo, address="16 Life Street", rent=3000, notes="6th floor walk up. No elevator.")
    with TestClient(app):
        pass
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "walkup" and l.floor == 6
    assert repo.get_settings()[df.G18_MARKER] == ne.RULES_VERSION
    assert len([d for d in repo.list_decisions() if d.summary.startswith("G18 note evidence:")]) == 1


def test_lifespan_with_a_failed_g15_3_pass_makes_g18_wait_quietly(repo, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    def boom(conn, force=False, backup=None):
        raise RuntimeError("synthetic migration failure")
    monkeypatch.setattr(df, "run_g15_3_migration", boom)
    _add(repo, address="17 Life Street", rent=3000, notes="Walk-up. No elevator.")
    with TestClient(app):
        pass
    assert df.G18_MARKER not in repo.get_settings()
    assert not [d for d in repo.list_decisions() if d.summary.startswith("G18")]


def test_per_database_settings_cover_g18():
    from nest import databases
    assert {df.G18_MARKER, df.G18_RESCORE_PENDING, df.NOTE_LLM_SETTING} <= databases.PER_DATABASE_SETTINGS


# --- rollback ----------------------------------------------------------------------------------------------------
def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_retract_script_dry_run_then_apply(repo, monkeypatch, capsys):
    _seed(repo)
    l = _capture(repo, monkeypatch, amenities=["laundry"], lat=TIMES_SQ[0], lng=TIMES_SQ[1],
                 description="6th floor walk up. No elevator. In-unit washer and dryer.")
    _lock(l.id, "good_light", True, column=False)
    l = repo.get_listing(l.id)
    assert l.floor == 6 and l.laundry == "in_unit" and _entry(l, "subway_walk_min")["from"] == "mta_stations"
    before = json.dumps(l.attributes, sort_keys=True)
    retract = _script("retract_note_evidence")
    assert retract.main([str(config.DB_PATH)]) == 0                   # dry run: nothing changes
    assert "dry run" in capsys.readouterr().out
    assert json.dumps(repo.get_listing(l.id).attributes, sort_keys=True) == before
    assert retract.main([str(config.DB_PATH), "--method", "llm", "--apply"]) == 0   # no LLM values here
    assert repo.get_listing(l.id).floor == 6
    assert retract.main([str(config.DB_PATH), "--apply"]) == 0
    l = repo.get_listing(l.id)
    assert l.floor is None and l.walkup_or_elevator == "unknown"
    assert l.laundry == "in_building" and _entry(l, "laundry")["from"] == "amenities"   # supersedes restored
    assert "subway_walk_min" not in l.attributes and l.nearest_subway == ""
    assert l.attributes["good_light"] is True and _entry(l, "good_light")["from"] == "human"
    assert [d for d in _note_logs(repo, l.id) if d.summary.startswith(f"Listing {l.id}: retracted")]
    assert repo.latest_score(l.id).blocked is False                   # rescored
