"""G15.3 lane B — scoring signals from evidence the store already holds + the fake 'rental' unit.

Load-bearing honesty (I2): every derived signal is POSITIVE evidence only (a missing amenity is
unknown, never a 'no'), FILL-ONLY (a known value — including a known negative like 'walkup' or
dishwasher=False — is never overwritten), and carries provenance under attributes['derived'] (I5);
the subway walk is an ESTIMATE and says so. Append-only (I6): the fake unit rows and their history
are kept, history is COPIED to the real unit. The startup migration is marker-gated, idempotent,
logged once, and can never keep the app from starting.
"""
from starlette.testclient import TestClient

from nest import data_foundation as df
from nest import db, normalize, services
from nest.domain import nyc_rules
from nest.models import Listing, utcnow_iso
from nest.seed import default_preferences
from nest.sources import se_detail

RENTAL_URL = "https://streeteasy.com/building/7004-broadway/rental/4958540"


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)          # within_budget is the one factor known up front


def _add(repo, score=True, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    if score:
        services.score_and_store(repo, l, log=False)
    return l.id


def _link_with_transit(conn, lid, url, address, stations):
    """Link a listing to its (building, unit) the normal way and give the building transit rows."""
    bid, uid = df.ensure_building_unit(conn, url, address)
    conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (uid, lid))
    for name, lines, feet in stations:
        conn.execute(
            "INSERT INTO transit_proximity (building_id, lines, station, distance_text, distance_feet, "
            "created_at) VALUES (?,?,?,?,?,?)", (bid, lines, name, "", feet, utcnow_iso()))
    conn.commit()
    return bid, uid


def _legacy_fake_unit(conn, slug):
    """Recreate what the OLD normalizer did to a /building/<slug>/rental/<id> URL: one fake
    unit literally numbered 'rental' in the (correct) building."""
    now = utcnow_iso()
    bid = conn.execute("INSERT INTO buildings (slug, created_at, updated_at) VALUES (?,?,?)",
                       (slug, now, now)).lastrowid
    uid = conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?,?,?)",
                       (bid, "rental", now)).lastrowid
    return bid, uid


def _history(conn, unit_id, date, price, ref="", event_type="listed"):
    conn.execute(
        "INSERT INTO property_history (unit_id, event_date, event_type, price, source_listing_ref, "
        "created_at) VALUES (?,?,?,?,?,?)", (unit_id, date, event_type, price, ref, utcnow_iso()))


def _migrate(force=False):
    conn = db.connect()
    try:
        return df.run_g15_3_migration(conn, force=force)
    finally:
        conn.close()


def _dim(score, key):
    return next(d for d in score.breakdown if d["key"] == key)


# --- the fake 'rental' unit: route keywords are never a unit -------------------
def test_unit_number_never_reads_a_route_keyword_as_a_unit():
    # building + rental route: falls through to the address '#1' suffix, else None
    assert normalize.unit_number(RENTAL_URL, "7004 Broadway #1") == "1"
    assert normalize.unit_number(RENTAL_URL, "7004 Broadway") is None
    assert normalize.unit_number(RENTAL_URL) is None
    assert normalize.unit_number("https://streeteasy.com/building/x-st/sale/99", "1 X St #2F") == "2f"
    # the building key for the same URL is unchanged (the real building)
    assert normalize.building_slug(RENTAL_URL) == "7004-broadway"


def test_unit_number_real_unit_urls_and_address_fallback_unchanged():
    assert normalize.unit_number("https://streeteasy.com/building/x-st/4d") == "4d"
    assert normalize.unit_number("https://streeteasy.com/building/x-st/4d?featured=1") == "4d"
    assert normalize.unit_number("https://streeteasy.com/building/x-st/studio") == "studio"   # a real SE unit label
    # bare /rental/<id>: no unit in the path -> the address suffix, else an honest None
    assert normalize.unit_number("https://streeteasy.com/rental/5084524", "9 W 17th St #4D") == "4d"
    assert normalize.unit_number("https://streeteasy.com/rental/5084524", "9 W 17th St") is None
    assert normalize.building_slug("https://streeteasy.com/rental/5084524") == "rental-5084524"
    assert normalize.unit_number(None, "123 Main St # 7B") == "7b"


# --- amenities -> signals: positive-only, exact slugs, precedence ---------------
def test_amenity_signals_each_rule_and_precedence():
    assert df.amenity_signals(["elevator"]) == {"walkup_or_elevator": ("elevator", "elevator")}
    assert df.amenity_signals(["laundry"]) == {"laundry": ("in_building", "laundry")}
    assert df.amenity_signals(["washer_dryer"]) == {"laundry": ("in_unit", "washer_dryer")}
    assert df.amenity_signals(["dishwasher"]) == {"dishwasher": (True, "dishwasher")}
    # washer_dryer (in-unit) wins over the building-level slug, whatever the order
    assert df.amenity_signals(["laundry", "washer_dryer"])["laundry"] == ("in_unit", "washer_dryer")
    assert df.amenity_signals(["washer_dryer", "laundry"])["laundry"] == ("in_unit", "washer_dryer")
    # label spellings normalize to the slug
    assert df.amenity_signals(["Washer/Dryer", "ELEVATOR"]) == {
        "laundry": ("in_unit", "washer_dryer"), "walkup_or_elevator": ("elevator", "elevator")}


def test_amenity_signals_are_positive_only_never_a_no():
    # absence is unknown, never walkup / 'none' / False
    assert df.amenity_signals(["fios_available", "hardwood_floors", "doorman"]) == {}
    assert df.amenity_signals([]) == {}
    assert df.amenity_signals(None) == {}
    assert df.amenity_signals("elevator") == {}                  # not a list -> no evidence
    # exact slugs only: a substring is never evidence
    assert df.amenity_signals(["no_elevator", "laundry_nearby", "dishwasher_ready"]) == {}


# --- walk minutes: the 10-minute boundary is exact -----------------------------
def test_walk_minutes_formula_and_boundary():
    assert df.walk_minutes(2112) == 10                           # 2112 * 1.25 / 264 == 10 exactly
    assert df.walk_minutes(2113) == 11
    assert df.walk_minutes(2112.0) == 10
    assert df.walk_minutes(264) == 2                             # ceil(1.25)
    assert df.walk_minutes(211) == 1
    assert df.walk_minutes(0) == 0
    for bad in (None, -1, "abc", float("nan"), float("inf"), True):
        assert df.walk_minutes(bad) is None                      # never a guessed number


# --- derive_fills: fill-only (pure) --------------------------------------------
def test_derive_fills_never_overwrites_a_known_value():
    cols = {"walkup_or_elevator": "walkup", "laundry": "none", "nearest_subway": "Known St",
            "subway_lines": "Q", "application_fee": 50.0}
    attrs = {"amenities": ["elevator", "laundry", "washer_dryer", "dishwasher"], "dishwasher": False,
             "subway_walk_min": 3, "application_fee": 20.0}
    station = {"station": "Other Av", "lines": "A", "distance_feet": 500}
    col_sets, attr_sets, prov = df.derive_fills(cols, attrs, station)
    assert col_sets == {} and attr_sets == {} and prov == {}


def test_derive_fills_fills_unknowns_with_provenance():
    cols = {"walkup_or_elevator": "unknown", "laundry": "unknown", "nearest_subway": "",
            "subway_lines": "", "application_fee": None}
    attrs = {"amenities": ["elevator", "washer_dryer", "dishwasher"], "application_fee": 20.0}
    station = {"station": "Test Av", "lines": "A, C", "distance_feet": 2112}
    col_sets, attr_sets, prov = df.derive_fills(cols, attrs, station)
    assert col_sets == {"walkup_or_elevator": "elevator", "laundry": "in_unit",
                        "nearest_subway": "Test Av", "subway_lines": "A, C", "application_fee": 20.0}
    assert attr_sets == {"dishwasher": True, "subway_walk_min": 10}
    assert prov["subway_walk_min"] == {"from": "transit_proximity", "station": "Test Av",
                                       "lines": "A, C", "distance_feet": 2112,
                                       "rule": "ceil(ft*1.25/264)", "value": 10, "estimate": True}
    assert prov["walkup_or_elevator"] == {"from": "amenities", "evidence": "elevator", "value": "elevator"}
    assert prov["application_fee"]["estimate"] is False


def test_derive_fills_station_pair_stays_coherent():
    station = {"station": "Test Av", "lines": "A", "distance_feet": 800}
    # a known station name for a DIFFERENT station: its blank lines are not filled from ours
    c, _, _ = df.derive_fills({"nearest_subway": "Other St", "subway_lines": ""}, {}, station)
    assert "subway_lines" not in c and "nearest_subway" not in c
    # the known half names the same station: the blank half is completed
    c, _, _ = df.derive_fills({"nearest_subway": "Test Av", "subway_lines": ""}, {}, station)
    assert c == {"subway_lines": "A"}


# --- the startup migration: gated, idempotent, logged ---------------------------
def test_migration_is_marker_gated_idempotent_and_logged_once(repo):
    _seed(repo)
    lid = _add(repo, address="1 Test Street #2A", url="https://streeteasy.com/building/1-test-street/2a",
               rent=2500, attributes={"amenities": ["elevator", "laundry"], "application_fee": 20.0})
    conn = db.connect()
    _link_with_transit(conn, lid, "https://streeteasy.com/building/1-test-street/2a", "1 Test Street #2A",
                       [("Near Av", "L", 1000), ("Far Av", "G", 4000)])
    conn.close()

    rep = _migrate()
    assert rep["gated"] is False and rep["listings_changed"] == 1
    assert rep["counts"]["walkup_or_elevator"] == 1 and rep["counts"]["subway_walk_min"] == 1
    settings = repo.get_settings()
    assert df.G15_3_MARKER in settings and settings[df.G15_3_RESCORE_PENDING] is True
    logs = [d for d in repo.list_decisions() if d.event_type == "migration" and "G15.3" in d.summary]
    assert len(logs) == 1 and logs[0].payload["counts"]["laundry"] == 1

    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "elevator" and l.laundry == "in_building"
    assert l.attributes["subway_walk_min"] == 5                   # nearest station (1000 ft), not the far one
    assert l.nearest_subway == "Near Av" and l.subway_lines == "L"
    assert l.application_fee == 20.0
    assert l.attributes["derived"]["subway_walk_min"]["station"] == "Near Av"

    # second run: the marker gates it (no-op, no second log)
    before = repo.get_listing(lid)
    assert _migrate() == {"gated": True, "changed": 0}
    # a FORCED re-run finds nothing left to fill (fill-only idempotency)
    forced = _migrate(force=True)
    assert forced["changed"] == 0 and sum(forced["counts"].values()) == 0
    assert repo.get_listing(lid) == before


def test_migration_keeps_known_values_on_real_rows(repo):
    """A listing that is a known walk-up keeps 'walkup' even though its amenity list says elevator."""
    _seed(repo)
    lid = _add(repo, address="2 Test Street #5", rent=2500, walkup_or_elevator="walkup", laundry="none",
               application_fee=50.0,
               attributes={"amenities": ["elevator", "laundry", "dishwasher"], "dishwasher": False,
                           "subway_walk_min": 3, "application_fee": 20.0})
    conn = db.connect()
    _link_with_transit(conn, lid, "https://streeteasy.com/building/2-test-street/5", "2 Test Street #5",
                       [("Near Av", "L", 5000)])
    conn.close()
    _migrate()
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "walkup" and l.laundry == "none"
    assert l.attributes["dishwasher"] is False and l.attributes["subway_walk_min"] == 3
    assert l.application_fee == 50.0
    assert set(l.attributes["derived"]) == {"nearest_subway", "subway_lines"}   # only the blanks


def test_listing_with_no_evidence_is_untouched(repo):
    _seed(repo)
    lid = _add(repo, address="3 Test Street", rent=2500, attributes={"amenities": ["fios_available"]})
    before = repo.get_listing(lid)
    rep = _migrate()
    assert rep["changed"] == 0 and repo.get_listing(lid) == before
    assert df.G15_3_RESCORE_PENDING not in repo.get_settings()      # nothing changed -> no rescore owed


# --- the fake-unit re-link: history COPIED, originals kept (I6) ------------------
def test_fake_unit_relink_copies_history_and_keeps_originals(repo):
    conn = db.connect()
    bid, fake = _legacy_fake_unit(conn, "7004-broadway")
    _history(conn, fake, "2025-01-01", 2400.0, "111")
    _history(conn, fake, "2025-03-01", None, "")                      # NULL price: copy must stay NULL-safe
    conn.commit()
    ids = [_add(repo, score=False, address="7004 Broadway #1", url=RENTAL_URL + suffix, rent=2400)
           for suffix in ("", "0")]
    conn.execute(f"UPDATE listings SET unit_id = ? WHERE id IN ({ids[0]}, {ids[1]})", (fake,))
    conn.commit()

    rep = _migrate()
    assert {r["listing_id"] for r in rep["relinked"]} == set(ids)
    real = conn.execute("SELECT id FROM units WHERE building_id = ? AND unit_number = '1'", (bid,)).fetchone()
    assert real is not None
    assert {r["unit_id"] for r in conn.execute(f"SELECT unit_id FROM listings WHERE id IN ({ids[0]}, {ids[1]})")} \
        == {real["id"]}
    # the fake unit row and its history are KEPT (append-only), and the history is COPIED
    assert conn.execute("SELECT COUNT(*) FROM units WHERE id = ?", (fake,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (fake,)).fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (real["id"],)).fetchone()[0] == 2
    assert rep["history_copied"] == 2
    # a forced re-run is idempotent (it finds nothing left on the fake unit to re-link)
    again = _migrate(force=True)
    assert again["relinked"] == [] and again["history_copied"] == 0
    assert conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (real["id"],)).fetchone()[0] == 2
    conn.close()


def test_history_copy_never_duplicates_a_null_bearing_event(repo):
    """The same apartment captured under both /building/x/1 and /building/x/rental/<id> puts the
    identical event on the real unit already. SQLite's UNIQUE treats NULLs as distinct, so only
    the NULL-safe (IS) lookup stops a NULL-date / NULL-price duplicate."""
    conn = db.connect()
    bid, fake = _legacy_fake_unit(conn, "7005-broadway")
    _history(conn, fake, "2025-01-01", 2400.0, "111")
    _history(conn, fake, None, None, "")
    real_id = conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?,?,?)",
                           (bid, "1", utcnow_iso())).lastrowid
    _history(conn, real_id, None, None, "")                          # already on the real unit
    conn.commit()
    lid = _add(repo, score=False, address="7005 Broadway #1",
               url="https://streeteasy.com/building/7005-broadway/rental/1", rent=2400)
    conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (fake, lid))
    conn.commit()
    rep = _migrate()
    assert conn.execute("SELECT unit_id FROM listings WHERE id = ?", (lid,)).fetchone()[0] == real_id
    assert rep["history_copied"] == 1                                # only the dated event is new
    assert conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (real_id,)).fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (fake,)).fetchone()[0] == 2
    conn.close()


def test_a_member_that_cannot_be_rekeyed_keeps_the_history_where_it_is(repo):
    """If one listing on a fake unit cannot be re-keyed honestly, its history is not handed to the
    other member's apartment wholesale: only snapshot-attributed events move (none here)."""
    conn = db.connect()
    bid, fake = _legacy_fake_unit(conn, "7006-broadway")
    _history(conn, fake, "2025-01-01", 2400.0, "111")
    _history(conn, fake, "2025-02-01", 2500.0, "222")
    conn.commit()
    a = _add(repo, score=False, address="7006 Broadway #1",
             url="https://streeteasy.com/building/7006-broadway/rental/1", rent=2400)
    b = _add(repo, score=False, address="7006 Broadway #rental",       # no honest unit: stays put
             url="https://streeteasy.com/building/7006-broadway/rental/2", rent=2500)
    conn.execute(f"UPDATE listings SET unit_id = ? WHERE id IN ({a}, {b})", (fake,))
    conn.commit()
    rep = _migrate()
    assert [r["listing_id"] for r in rep["relinked"]] == [a]
    assert conn.execute("SELECT unit_id FROM listings WHERE id = ?", (b,)).fetchone()[0] == fake
    assert rep["history_copied"] == 0 and rep["history_unattributed"] == 2
    conn.close()


def test_plural_route_keywords_are_never_units_either():
    assert normalize.unit_number("https://streeteasy.com/building/x/rentals/1") is None
    assert normalize.unit_number("https://streeteasy.com/building/x/sales/1") is None
    assert normalize.unit_number("https://streeteasy.com/building/x/rentals/1", "1 X St #3A") == "3a"


def test_an_unreadable_attributes_cell_is_skipped_not_rewritten(repo):
    lid = _add(repo, score=False, address="9 Broken Street", rent=2500)
    conn = db.connect()
    _link_with_transit(conn, lid, "https://streeteasy.com/building/9-broken-street/1", "9 Broken Street #1",
                       [("Near Av", "L", 1000)])
    conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", ("{not json", lid))
    conn.commit()
    _migrate()
    assert conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0] == "{not json"
    conn.close()


def test_a_mid_migration_failure_rolls_back_every_step(repo, monkeypatch):
    """ONE transaction: a failure after the re-link and the unit-attribute fix leaves no trace of
    either, the marker and the rescore flag unset, and no success entry — the next start retries."""
    import pytest

    conn = db.connect()
    bid, fake = _legacy_fake_unit(conn, "7007-broadway")
    _history(conn, fake, "2025-01-01", 2400.0, "111")
    conn.commit()
    lid = _add(repo, score=False, address="7007 Broadway #1",
               url="https://streeteasy.com/building/7007-broadway/rental/1", rent=2400,
               attributes={"unit": "rental", "amenities": ["elevator"]})
    conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (fake, lid))
    conn.commit()
    units = conn.execute("SELECT COUNT(*) FROM units").fetchone()[0]
    hist = conn.execute("SELECT COUNT(*) FROM property_history").fetchone()[0]
    conn.close()
    before = repo.get_listing(lid)

    def boom(conn, listing_id):
        raise RuntimeError("synthetic failure after the relink + unit-attribute steps")
    monkeypatch.setattr(df, "apply_derived_signals", boom)
    with pytest.raises(RuntimeError):
        _migrate()

    conn = db.connect()
    assert conn.execute("SELECT unit_id FROM listings WHERE id = ?", (lid,)).fetchone()[0] == fake
    assert conn.execute("SELECT COUNT(*) FROM units").fetchone()[0] == units
    assert conn.execute("SELECT COUNT(*) FROM property_history").fetchone()[0] == hist
    conn.close()
    assert repo.get_listing(lid) == before                           # the unit-attribute fix too
    s = repo.get_settings()
    assert df.G15_3_MARKER not in s and df.G15_3_RESCORE_PENDING not in s
    assert not [d for d in repo.list_decisions() if d.event_type == "migration" and "G15.3" in d.summary]


def test_fake_unit_with_two_real_units_copies_only_attributed_history(repo):
    conn = db.connect()
    bid, fake = _legacy_fake_unit(conn, "the-solis")
    _history(conn, fake, "2025-01-01", 2000.0, "A")                   # seeded by listing a's capture
    _history(conn, fake, "2025-02-01", 3000.0, "B")                   # seeded by listing b's capture
    _history(conn, fake, "2024-12-01", 1000.0, "?")                   # nobody's snapshot proves it
    conn.commit()
    a = _add(repo, score=False, address="558 Communipaw Avenue #205", url="https://streeteasy.com/building/the-solis/rental/1")
    b = _add(repo, score=False, address="558 Communipaw Avenue #310", url="https://streeteasy.com/building/the-solis/rental/2")
    conn.execute(f"UPDATE listings SET unit_id = ? WHERE id IN ({a}, {b})", (fake,))
    df.write_snapshot(conn, a, "u", {"_blocks": {"property_history": [
        {"event_date": "2025-01-01", "event_type": "listed", "price": 2000, "source_listing_ref": "A"}]}})
    df.write_snapshot(conn, b, "u", {"_blocks": {"property_history": [
        {"event_date": "2025-02-01", "event_type": "listed", "price": 3000, "source_listing_ref": "B"}]}})
    conn.commit()

    rep = _migrate()
    ua = conn.execute("SELECT unit_id FROM listings WHERE id = ?", (a,)).fetchone()[0]
    ub = conn.execute("SELECT unit_id FROM listings WHERE id = ?", (b,)).fetchone()[0]
    assert ua != ub and fake not in (ua, ub)
    refs = lambda u: {r[0] for r in conn.execute("SELECT source_listing_ref FROM property_history WHERE unit_id = ?", (u,))}
    assert refs(ua) == {"A"} and refs(ub) == {"B"}
    assert refs(fake) == {"A", "B", "?"}                                 # originals retained
    assert rep["history_copied"] == 2 and rep["history_unattributed"] == 1
    conn.close()


def test_fabricated_rental_unit_attribute_is_corrected_and_the_false_fold_unfolds(repo):
    """dedup reads equal unit tokens as POSITIVE evidence: 'rental' == 'rental' folded two different
    apartments. After the correction the pair is a (flag-only) suggestion, not a fold."""
    _seed(repo)
    kw = dict(address="55 Fold Street", rent=2500, bedrooms=1)
    a = _add(repo, url="https://streeteasy.com/building/55-fold-street/rental/1",
             attributes={"unit": "rental", "amenities": ["elevator"]}, **kw)
    b = _add(repo, url="https://streeteasy.com/building/55-fold-street/rental/2", attributes={"unit": "rental"}, **kw)
    keep = _add(repo, url="https://streeteasy.com/building/55-fold-street/4d", address="55 Fold Street #4D",
                rent=2500, bedrooms=1, attributes={"unit": "4d"})
    assert [a, b] in services.compute_dedup(repo)["folds"]              # the false fold (before)

    rep = _migrate()
    assert sorted(rep["unit_attr_fixed"]) == [a, b]
    la = repo.get_listing(a)
    assert "unit" not in la.attributes                                   # no unit expressed -> honest unknown
    assert la.attributes["derived"]["unit"]["corrected_from"] == "rental"
    assert "walkup_or_elevator" in la.attributes["derived"]              # provenance MERGED, not replaced
    assert repo.get_listing(keep).attributes["unit"] == "4d"             # a real unit is untouched
    assert services.compute_dedup(repo)["folds"] == []                   # un-folded (after)


# --- the effects the Human asked for ---------------------------------------------
def test_application_fee_column_fill_reaches_the_upfront_cost(repo):
    _seed(repo)
    lid = _add(repo, address="4 Test Street", rent=2000, security_deposit=2000,
               attributes={"application_fee": 20.0})
    assert nyc_rules.upfront_cost(repo.get_listing(lid))["total"] == 4000.0   # fee parked in attributes
    _migrate()
    up = nyc_rules.upfront_cost(repo.get_listing(lid))
    assert up["application_fee"] == 20.0 and up["total"] == 4020.0
    assert "application_fee" not in up["unknown_components"]


def test_startup_step_rescored_so_known_dims_increase(repo):
    _seed(repo)
    lid = _add(repo, address="5 Test Street #3C", rent=2500,
               attributes={"amenities": ["elevator", "washer_dryer", "dishwasher"]})
    conn = db.connect()
    _link_with_transit(conn, lid, "https://streeteasy.com/building/5-test-street/3c", "5 Test Street #3C",
                       [("Near Av", "L", 900)])
    conn.close()
    assert repo.latest_score(lid).metrics["known_dims"] == 1             # only within-budget

    rep = services.run_g15_3_startup(repo)
    assert rep["rescored"] == 1
    s = repo.latest_score(lid)
    assert s.metrics["known_dims"] == 5                                  # + laundry, subway, elevator, dishwasher
    assert repo.get_settings()[df.G15_3_RESCORE_PENDING] is False
    near = _dim(s, "near_subway")
    assert near["state"] == "good" and "subway_walk_min≈5, est. from station distance" in near["detail"]
    # a later run is a gated no-op: no second rescore
    assert "rescored" not in services.run_g15_3_startup(repo)


def test_ten_minute_boundary_through_the_scorer(repo):
    _seed(repo)
    ids = {}
    for feet in (2112, 2113):
        lid = _add(repo, address=f"{feet} Test Street", rent=2500)
        conn = db.connect()
        _link_with_transit(conn, lid, f"https://streeteasy.com/building/{feet}-test-street/1",
                           f"{feet} Test Street #1", [("Stop", "Q", feet)])
        conn.close()
        ids[feet] = lid
    services.run_g15_3_startup(repo)
    assert _dim(repo.latest_score(ids[2112]), "near_subway")["state"] == "good"
    assert _dim(repo.latest_score(ids[2113]), "near_subway")["state"] == "bad"


def test_a_human_edit_is_not_labelled_an_estimate(repo):
    _seed(repo)
    lid = _add(repo, address="6 Test Street", rent=2500)
    conn = db.connect()
    _link_with_transit(conn, lid, "https://streeteasy.com/building/6-test-street/1", "6 Test Street #1",
                       [("Stop", "Q", 2000)])
    conn.close()
    services.run_g15_3_startup(repo)
    l = repo.get_listing(lid)
    l.attributes["subway_walk_min"] = 4                                  # she corrected it by hand
    repo.update_listing(l)
    s = services.score_and_store(repo, repo.get_listing(lid), log=False)
    assert "subway_walk_min=4)" in _dim(s, "near_subway")["detail"]     # '=' — not '≈', no 'est.'


def test_a_failed_rescore_is_retried_on_the_next_start(repo, monkeypatch):
    _seed(repo)
    _add(repo, address="7 Test Street", rent=2500, attributes={"amenities": ["elevator"]})
    real = services.rescore_all

    def boom(*a, **k):
        raise RuntimeError("synthetic rescore failure")
    monkeypatch.setattr(services, "rescore_all", boom)
    rep = services.run_g15_3_startup(repo)                              # never raises
    assert rep["stage"] == "rescore" and "error" in rep
    assert repo.get_settings()[df.G15_3_RESCORE_PENDING] is True       # still owed
    monkeypatch.setattr(services, "rescore_all", real)
    assert services.run_g15_3_startup(repo)["rescored"] == 1           # paid on the next start
    assert repo.get_settings()[df.G15_3_RESCORE_PENDING] is False


# --- detail ingest derives for NEW captures -------------------------------------
def _fake_parse(amenities, feet, fee=20.0):
    def parse(html, url):
        clean = (url or "").split("?")[0]
        address = "100 Ingest Street #4D"
        return {"url": clean, "address": address, "unit": se_detail.normalize_unit(clean, address),
                "neighborhood": "Testville", "bedrooms": 1, "rent": 2500.0, "application_fee": fee,
                "amenities": amenities, "source": "streeteasy", "capture_kind": "detail",
                "_parse_status": "parsed",
                "_blocks": {"property_history": [], "media": [], "conflicts": [],
                            "transit": [{"station": "Ingest Av", "lines": "A, C",
                                         "distance_text": "", "distance_feet": feet}]}}
    return parse


def test_detail_ingest_derives_signals_for_a_new_capture(repo, monkeypatch):
    monkeypatch.setattr(se_detail, "parse_detail", _fake_parse(["elevator", "laundry", "dishwasher"], 1056))
    url = "https://streeteasy.com/building/100-ingest-street/rental/555"
    conn = db.connect()
    res = df.ingest_detail(conn, url, "<html></html>")
    conn.commit()
    l = repo.get_listing(res["listing_id"])
    assert l.application_fee == 20.0                                     # the column, not just the attribute
    assert l.attributes["application_fee"] == 20.0                       # (kept for compatibility)
    assert l.attributes["unit"] == "4d"                                  # never the 'rental' route keyword
    assert l.walkup_or_elevator == "elevator" and l.laundry == "in_building"
    assert l.attributes["dishwasher"] is True and l.attributes["subway_walk_min"] == 5
    assert "subway_walk_min" in res["derived"] and "application_fee" not in res["derived"]
    unit = conn.execute("SELECT u.unit_number FROM listings l JOIN units u ON u.id = l.unit_id "
                        "WHERE l.id = ?", (res["listing_id"],)).fetchone()
    assert unit is not None and unit[0] == "4d"                          # linked to the REAL unit
    # a second ingest of the same page derives nothing new and changes nothing
    res2 = df.ingest_detail(conn, url, "<html></html>")
    assert res2["derived"] == [] and res2["changed"] == []
    conn.close()


def test_capture_route_rescores_after_the_derivation(repo, monkeypatch):
    _seed(repo)
    monkeypatch.setattr(se_detail, "parse_detail", _fake_parse(["washer_dryer"], 1056))
    out = services.ingest_capture(repo, "https://streeteasy.com/building/100-ingest-street/4d",
                                  "t", "detail", "<html></html>")
    assert out["ok"]
    lid = repo.get_listing_by_url("https://streeteasy.com/building/100-ingest-street/4d").id
    s = repo.latest_score(lid)
    assert _dim(s, "laundry")["state"] == "good" and _dim(s, "near_subway")["state"] == "good"


# --- the lifespan hook can never keep the app from starting ----------------------
def test_lifespan_survives_a_failing_migration(repo, monkeypatch):
    def boom(conn, force=False, backup=None):
        raise RuntimeError("synthetic migration failure")
    monkeypatch.setattr(df, "run_g15_3_migration", boom)
    from nest.web.app import app
    with TestClient(app) as c:                                           # startup completed
        assert c.get("/welcome").status_code < 500
    failed = [d for d in repo.list_decisions() if d.event_type == "migration" and "FAILED" in d.summary]
    assert failed and failed[0].payload["stage"].startswith("migration")
    assert df.G15_3_MARKER not in repo.get_settings()                   # retried on the next start


def test_lifespan_guard_catches_even_an_unexpected_raise(repo, monkeypatch):
    def boom(r):
        raise RuntimeError("synthetic startup failure")
    monkeypatch.setattr(services, "run_g15_3_startup", boom)
    from nest.web.app import app
    with TestClient(app) as c:
        assert c.get("/welcome").status_code < 500


def test_lifespan_runs_the_migration_once(repo):
    _seed(repo)
    lid = _add(repo, address="8 Test Street", rent=2500, attributes={"amenities": ["elevator"]})
    from nest.web.app import app
    with TestClient(app):
        pass
    assert repo.get_listing(lid).walkup_or_elevator == "elevator"
    assert _dim(repo.latest_score(lid), "elevator")["state"] == "good"   # rescored at startup
    with TestClient(app):
        pass
    logs = [d for d in repo.list_decisions() if d.event_type == "migration" and "G15.3" in d.summary]
    assert len(logs) == 1
    assert logs[0].payload["listing_ids"]["walkup_or_elevator"] == [lid]   # auditable per listing
