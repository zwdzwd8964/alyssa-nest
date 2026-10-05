"""G16 — unit identity: one key per apartment, newest wins per field, history kept.

The Human approved the G16 data-model review on 2026-10-01. Load-bearing guarantees:
- Identity = identity address (ordinals and unit words collapsed) + unit number + locality.
  The same street line in two localities is two buildings; one building seen under two URL
  slugs is one building. The integer id stays the primary key.
- A listing with no unit number gets its OWN provisional unit, never one shared row.
- Only a shared StreetEasy listing ID merges two rows on its own; with a unit number missing
  every other match is a suggestion a person confirms — twin units, cross-post or relist,
  picked by seen times, brokers and rent. Shared photos never decide.
- Market fields take the newest value by source strength (detail over search card, a typed
  rent is never replaced by a card); physical facts are fill-only with conflicts recorded.
  Every capture writes an observation row; nothing is deleted (I6).
- The one-time migration is marker-gated, has a dry run that writes nothing, retires the
  not-a-listing rows by status without moving any preference weight, and keeps every row.
"""
from contextlib import closing

from fastapi.testclient import TestClient

from nest import config, normalize, services
from nest import data_foundation as df
from nest.domain import dedup
from nest.models import Listing, utcnow_iso
from nest.seed import default_preferences
from nest.sources import se_detail

HTML = {"accept": "text/html,application/xhtml+xml"}


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)


def _card(url, address, price, beds=1, baths=1, sqft=None, broker=None, hood="Bayonne"):
    beds_txt = "Studio" if beds == 0 else f"{beds} bed"
    sq = f'<div class="BedsBathsSqft-module__item">{sqft} ft²</div>' if sqft else ""
    by = f"<div><span>Listing by {broker}</span></div>" if broker else ""
    return f"""<div data-testid="listing-card">
  <div class="ListingDescription-module__title">Apartment in {hood}</div>
  <a class="addressTextAction" href="{url}">{address}</a>
  <div class="PriceInfo-module__priceRow">${price:,}</div>
  <div class="BedsBathsSqft-module__item">{beds_txt}</div>
  <div class="BedsBathsSqft-module__item">{baths} bath</div>{sq}{by}
</div>"""


def _page(*cards):
    return "<html><body>" + "".join(cards) + "</body></html>"


SEARCH_URL = "https://streeteasy.com/for-rent/bayonne"


def _capture(repo, *cards):
    return services.ingest_capture(repo, SEARCH_URL, "search", "search", _page(*cards))


def _obs(repo, lid):
    return repo.list_observations([lid]).get(lid, [])


# --- normalize: the identity parts ------------------------------------------------
def test_identity_address_collapses_ordinals_and_unit_words():
    assert normalize.identity_address("248 West 64th Street") == normalize.identity_address("248 W 64 St")
    assert normalize.identity_address("123 Main St Apt 4B") == normalize.identity_address("123 Main Street #4B")
    assert normalize.identity_address("Fifth Avenue 10") == "5 avenue 10"
    assert normalize.identity_address("75-25 153rd Street") == "75 25 153 street"   # Queens number kept
    assert normalize.identity_address("26-41 3rd Street") != normalize.identity_address("26-45 3rd Street")
    # canonical_address is untouched: the DHCR rent-stab dataset is keyed by it
    assert normalize.canonical_address("1277 East 14th Street #708A") == "1277 east 14th street"


def test_locality_from_slug_then_neighborhood_never_guessed():
    assert normalize.locality("https://streeteasy.com/building/1208-50-street-north_bergen/1") == "north bergen"
    assert normalize.locality("https://streeteasy.com/building/244-west-64-street-new_york/5h") == "manhattan"
    assert normalize.locality("https://streeteasy.com/building/75-25-153rd-street/2", "Briarwood") == "queens"
    assert normalize.locality("https://streeteasy.com/building/the-solis/rental/1", "McGinley Square") == "jersey city"
    assert normalize.locality(None, "Park Slope, Brooklyn") == "brooklyn"
    assert normalize.locality("https://streeteasy.com/building/the-opal/444") == ""     # a name, not a place
    assert normalize.locality(None, "Somewhere Unknown") == ""
    assert normalize.address_key("992 Broadway", "") == ""                              # unkeyed, never merges
    assert normalize.address_key("992 Broadway #1", "bayonne") == "992 broadway|bayonne"


def test_se_listing_id_from_url_shapes_and_detail_attribute():
    assert normalize.se_listing_id("https://streeteasy.com/rental/5039231") == "5039231"
    assert normalize.se_listing_id("https://streeteasy.com/building/x/rental/4958540") == "4958540"
    assert normalize.se_listing_id("https://streeteasy.com/building/x/2", {"listing_id": 5081226}) == "5081226"
    assert normalize.se_listing_id("https://streeteasy.com/building/x/2") is None
    assert normalize.se_listing_id("https://streeteasy.com/building/x/2", {"listing_id": True}) is None


# --- ensure_building_unit: buildings by key, aliases, provisional units ---------------
def test_one_building_under_two_url_shapes_and_two_cities_stay_apart(repo):
    with closing(repo._conn()) as conn:
        b1, u1 = df.ensure_building_unit(conn, "https://streeteasy.com/building/992-broadway-bayonne/1",
                                         "992 Broadway #1", neighborhood="Bayonne")
        b2, _ = df.ensure_building_unit(conn, "https://streeteasy.com/rental/5039231", "992 Broadway",
                                        neighborhood="Bayonne", listing_id=9, se_id="5039231")
        b3, _ = df.ensure_building_unit(conn, "https://streeteasy.com/rental/777", "992 Broadway",
                                        neighborhood="Williamsburg", listing_id=10, se_id="777")
        conn.commit()
        assert b1 == b2                                    # one building, met through its address key
        assert b3 != b1                                    # same street line, another city
        aliases = {r["slug"] for r in conn.execute("SELECT slug FROM building_aliases WHERE building_id = ?", (b1,))}
        assert {"992-broadway-bayonne", "rental-5039231"} <= aliases


def test_no_unit_listings_get_their_own_provisional_units(repo):
    with closing(repo._conn()) as conn:
        url = "https://streeteasy.com/building/4317-bergen-turnpike-north_bergen/rental/4952448"
        _, ua = df.ensure_building_unit(conn, url, "4317 Bergen Turnpike", listing_id=1, se_id="4952448")
        _, ub = df.ensure_building_unit(conn, url.replace("4952448", "4952449"), "4317 Bergen Turnpike",
                                        listing_id=2, se_id="4952449")
        _, ua2 = df.ensure_building_unit(conn, url, "4317 Bergen Turnpike", listing_id=3, se_id="4952448")
        conn.commit()
        assert ua != ub                                    # two ads, two provisional units — never shared
        assert ua2 == ua                                   # the same listing ID is the same ad
        rows = {r["id"]: r for r in conn.execute("SELECT id, unit_number, provisional FROM units")}
        assert rows[ua]["provisional"] == 1 and rows[ua]["unit_number"] == "~4952448"


def test_unknown_locality_joins_only_with_agreeing_coordinates(repo):
    with closing(repo._conn()) as conn:
        b1, _ = df.ensure_building_unit(conn, None, "500 Example Road #1", lat=40.70, lng=-74.00)
        near, _ = df.ensure_building_unit(conn, None, "500 Example Rd #2", lat=40.70001, lng=-74.00001)
        far, _ = df.ensure_building_unit(conn, None, "500 Example Road #3", lat=40.80, lng=-73.90)
        conn.commit()
        assert near == b1 and far != b1


# --- capture: seen times, unit links, observations, newest-wins by source strength ------
def test_a_search_capture_links_stamps_and_observes(repo):
    _seed(repo)
    _capture(repo, _card("https://streeteasy.com/building/1-pine-st-bayonne/3a", "1 Pine Street #3A", 1800))
    l = repo.get_listing_by_url("https://streeteasy.com/building/1-pine-st-bayonne/3a")
    with closing(repo._conn()) as conn:
        row = conn.execute("SELECT unit_id, first_seen_at, last_seen_at FROM listings WHERE id = ?", (l.id,)).fetchone()
    assert row["unit_id"] is not None and row["first_seen_at"] and row["last_seen_at"]
    obs = _obs(repo, l.id)
    assert len(obs) == 1 and obs[0]["page_kind"] == "search" and obs[0]["rent"] == 1800


def test_a_newer_search_rent_replaces_an_older_search_rent_and_keeps_history(repo):
    _seed(repo)
    url = "https://streeteasy.com/building/226-70-street-guttenberg/1"
    _capture(repo, _card(url, "226 70th Street #1", 1900, broker="EXP Realty LLC"))
    _capture(repo, _card(url, "226 70th Street #1", 1750, broker="EXP Realty LLC"))
    l = repo.get_listing_by_url(url)
    assert l.rent == 1750                                          # the newest value leads
    obs = _obs(repo, l.id)
    assert [o["rent"] for o in obs] == [1750, 1900]                # every capture kept
    assert obs[0]["fields"]["changes"] == [{"field": "rent", "old": 1900.0, "new": 1750.0}]


def test_a_search_card_never_overrides_a_detail_rent_or_a_typed_rent(repo):
    _seed(repo)
    url = "https://streeteasy.com/building/2-oak-st-bayonne/4"
    _capture(repo, _card(url, "2 Oak Street #4", 2000))
    l = repo.get_listing_by_url(url)
    l.attributes["rent_source"] = "detail"
    repo.update_listing(l)
    _capture(repo, _card(url, "2 Oak Street #4", 1850))
    assert repo.get_listing_by_url(url).rent == 2000               # detail is the stronger source
    assert len(_obs(repo, l.id)) == 2                              # the capture is still recorded

    murl = "https://streeteasy.com/building/3-elm-st-bayonne/5"
    m = Listing(address="3 Elm Street #5", rent=2100, url=murl, source="manual")
    m.id = repo.add_listing(m)
    _capture(repo, _card(murl, "3 Elm Street #5", 1999))
    assert repo.get_listing(m.id).rent == 2100                     # a person's rent is never replaced


def test_a_physical_fact_that_disagrees_is_recorded_not_written(repo):
    _seed(repo)
    url = "https://streeteasy.com/building/4-ash-st-bayonne/6"
    _capture(repo, _card(url, "4 Ash Street #6", 1700, beds=1, sqft=500))
    _capture(repo, _card(url, "4 Ash Street #6", 1700, beds=2, sqft=500))
    l = repo.get_listing_by_url(url)
    assert l.bedrooms == 1
    conflicts = l.attributes.get("conflicts")
    assert conflicts and conflicts[0]["field"] == "bedrooms" and conflicts[0]["seen"] == 2


def test_the_same_listing_id_under_another_url_is_the_same_row(repo):
    _seed(repo)
    _capture(repo, _card("https://streeteasy.com/building/5-fir-st-bayonne/rental/777", "5 Fir Street", 1600))
    n = repo.count_listings()
    _capture(repo, _card("https://streeteasy.com/rental/777", "5 Fir Street", 1600))
    assert repo.count_listings() == n                              # matched by listing ID, not inserted


def _fake_detail(rent, sqft, listing_id="9001"):
    def parse(html, url):
        return {"url": url.split("?")[0], "address": "6 Birch Street #7", "unit": "7",
                "neighborhood": "Bayonne", "bedrooms": 1, "rent": rent, "sqft": sqft,
                "listing_id": listing_id, "source": "streeteasy", "capture_kind": "detail",
                "_parse_status": "parsed",
                "_blocks": {"property_history": [], "transit": [], "media": [], "conflicts": []}}
    return parse


def test_a_live_detail_capture_applies_newest_wins_with_detail_strength(repo, monkeypatch):
    _seed(repo)
    url = "https://streeteasy.com/building/6-birch-st-bayonne/7"
    monkeypatch.setattr(se_detail, "parse_detail", _fake_detail(2200, 600))
    services.ingest_capture(repo, url, "t", "detail", "<html></html>")
    monkeypatch.setattr(se_detail, "parse_detail", _fake_detail(2050, 640))
    services.ingest_capture(repo, url, "t", "detail", "<html></html>")
    l = repo.get_listing_by_url(url)
    assert l.rent == 2050 and l.sqft == 600                        # rent newest; size kept
    assert l.attributes["rent_source"] == "detail"
    assert any(c["field"] == "sqft" and c["seen"] == 640 for c in l.attributes["conflicts"])
    assert repo.count_listings() == 1


# --- the dedup ladder (pure, with identity facts) ------------------------------------
def L(**kw):
    return Listing(**kw)


def F(se=None, first="2026-07-02T10:00:00+00:00", last=None, unit=None, prov=False, loc="", bld=1):
    return {"se_id": se, "first_seen": first, "last_seen": last or first, "unit_number": unit,
            "provisional": prov, "locality": loc, "building_id": bld}


def test_a_shared_listing_id_is_the_only_no_person_merge():
    a = L(id=1, address="417 Gregory Avenue", bedrooms=1, rent=1650)
    b = L(id=2, address="417 Gregory Avenue #2", bedrooms=1, rent=1650)
    assert dedup.dup_confidence(a, b, fa=F(se="5081226"), fb=F(se="5081226"))[0] == "high"


def test_shared_photos_do_not_make_two_units_one():
    # 1 Mallory Avenue #423 and #410 share 32 photos in the real corpus: still two apartments.
    a = L(id=48, address="1 Mallory Avenue #423", bedrooms=0, rent=1900)
    b = L(id=51, address="1 Mallory Avenue #410", bedrooms=0, rent=1950)
    level, _, conflict = dedup.dup_confidence(a, b, fa=F(), fb=F())
    assert level == "low" and conflict


def test_twin_units_cross_post_and_relist_are_questions_never_folds():
    by = lambda n: {"listed_by": n}
    # 4317 Bergen Turnpike: consecutive listing IDs, same broker, same rent -> maybe twin units
    a = L(id=164, address="4317 Bergen Turnpike", bedrooms=0, rent=1950, attributes=by("Del Forno Real Estate"))
    b = L(id=350, address="4317 Bergen Turnpike", bedrooms=0, rent=1950, attributes=by("Del Forno Real Estate"))
    lv, why, _ = dedup.dup_confidence(a, b, fa=F(se="4952449"), fb=F(se="4952448", first="2026-07-05T10:00:00+00:00"))
    assert lv == "medium" and "twin" in why[0]
    # 207 39th Street: seen together, two brokers, same rent -> maybe one apartment cross-posted
    a = L(id=293, address="207 39th Street", bedrooms=0, rent=2000, sqft=450, attributes=by("West Hoboken Residential"))
    b = L(id=299, address="207 39th Street", bedrooms=0, rent=2000, sqft=450, attributes=by("Terrane Realty Advisors"))
    lv, why, _ = dedup.dup_confidence(a, b, fa=F(se="5001933"), fb=F(se="5032361"))
    assert lv == "medium" and "cross-posted" in why[0]
    # 226 70th Street: $1,900 on July 2, then $1,750 on July 5, never seen together -> maybe relisted
    a = L(id=318, address="226 70th Street", bedrooms=1, rent=1900, attributes=by("EXP Realty LLC"))
    b = L(id=368, address="226 70th Street", bedrooms=1, rent=1750, attributes=by("EXP Realty LLC"))
    lv, why, _ = dedup.dup_confidence(a, b, fa=F(se="4921044"), fb=F(first="2026-07-05T10:00:00+00:00"))
    assert lv == "medium" and "relisted" in why[0]


def test_a_different_physical_fact_or_place_means_different_apartments():
    a = L(id=1, address="10 Main Street", bedrooms=1, rent=2000, attributes={"baths": 1})
    b = L(id=2, address="10 Main Street", bedrooms=1, rent=2000, attributes={"baths": 2})
    assert dedup.dup_confidence(a, b, fa=F(), fb=F())[0] == "low"
    c = L(id=3, address="10 Main Street", bedrooms=1, rent=2000, sqft=450)
    d = L(id=4, address="10 Main Street", bedrooms=1, rent=2000, sqft=700)
    assert dedup.dup_confidence(c, d, fa=F(), fb=F())[0] == "low"
    e = L(id=5, address="992 Broadway", bedrooms=0, rent=1600)
    f = L(id=6, address="992 Broadway", bedrooms=0, rent=1600)
    assert dedup.dup_confidence(e, f, fa=F(loc="bayonne"), fb=F(loc="brooklyn"))[0] == "low"


def test_one_unit_folds_as_one_apartment_unless_two_live_ads_disagree():
    a = L(id=1, address="7004 Broadway #1", bedrooms=1, rent=1550)
    b = L(id=2, address="7004 Broadway #1", bedrooms=1, rent=1730)
    # relisted later at a new price: one apartment, the newest listing leads
    lv, why, _ = dedup.dup_confidence(a, b, fa=F(), fb=F(first="2026-09-01T10:00:00+00:00"))
    assert lv == "high" and "newest listing leads" in why[0]
    # two ads posted together (listing IDs 4958539 / 4958540) at different rents: a person decides
    lv, why, conflict = dedup.dup_confidence(a, b, fa=F(se="4958539"), fb=F(se="4958540"))
    assert lv == "medium" and conflict


def test_the_card_of_a_fold_is_led_by_the_newest_listing(repo):
    _seed(repo)
    old = Listing(address="9 Cedar Street #2", bedrooms=1, rent=2400, neighborhood="Bayonne",
                  url="https://streeteasy.com/building/9-cedar-st-bayonne/2")
    old.id = repo.add_listing(old)
    new = Listing(address="9 Cedar Street #2", bedrooms=1, rent=2250, neighborhood="Bayonne",
                  url="https://streeteasy.com/rental/888", attributes={"unit": "2"})
    new.id = repo.add_listing(new)
    with closing(repo._conn()) as conn:
        for lid in (old.id, new.id):
            df.record_capture(conn, lid, None, "search", observed={})
        conn.execute("UPDATE listings SET first_seen_at = '2026-07-01T00:00:00+00:00', "
                     "last_seen_at = '2026-07-01T00:00:00+00:00' WHERE id = ?", (old.id,))
        conn.commit()
    for l in (repo.get_listing(old.id), repo.get_listing(new.id)):
        services.score_and_store(repo, l, log=False)
    rows = services.ranked_grouped(repo, statuses=["active"])
    folded = [r for r in rows if r.get("fold")]
    assert len(folded) == 1 and len(rows) == 1
    assert folded[0]["listing"].rent == 2250                       # the newest listing's rent
    assert folded[0]["fold"]["members"][0]["listing"].id == new.id
    assert any(c["field"] == "rent" and c["kind"] == "history" for c in folded[0]["fold"]["conflicts"])


# --- the one-time migration -----------------------------------------------------------
def _legacy_db(repo):
    """Build what a pre-G16 database looks like: a building split under two slugs, a shared
    '' unit holding two different no-unit listings (with price history), a search page stored
    as a $0 place, an unlinked search stub, and rows with no seen times."""
    with closing(repo._conn()) as conn:
        now = utcnow_iso()

        def listing(url, address, rent, hood="Bayonne", unit_id=None, beds=0):
            cur = conn.execute(
                "INSERT INTO listings (address, neighborhood, bedrooms, rent, source, url, attributes, status, "
                "created_at, unit_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (address, hood, beds, rent, "streeteasy", url, "{}", "active", now, unit_id))
            return int(cur.lastrowid)

        def building(slug, address):
            return int(conn.execute("INSERT INTO buildings (slug, address, created_at, updated_at) VALUES (?,?,?,?)",
                                    (slug, address, now, now)).lastrowid)

        def unit(bid, number):
            return int(conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?,?,?)",
                                    (bid, number, now)).lastrowid)

        b1 = building("992-broadway-bayonne", "992 broadway")
        b2 = building("rental-5039231", "992 broadway")              # the same building, a second slug
        u1 = unit(b1, "1")
        blank = unit(b2, "")
        ids = {
            "unit1": listing("https://streeteasy.com/building/992-broadway-bayonne/1", "992 Broadway #1", 1600, unit_id=u1),
            "noA": listing("https://streeteasy.com/rental/5039231", "992 Broadway", 1600, unit_id=blank),
            "noB": listing("https://streeteasy.com/rental/5039299", "992 Broadway", 1650, unit_id=blank),
            "stub": listing("https://streeteasy.com/for-rent/nyc/price:1000-2000%7Cin_rect:1,2,3,4", "75-25 153rd Street", 0),
            "unlinked": listing("https://streeteasy.com/building/12-pine-st-bayonne/2b", "12 Pine Street #2B", 1700),
        }
        conn.execute("INSERT INTO property_history (unit_id, event_date, event_type, price, source_listing_ref, "
                     "created_at) VALUES (?,?,?,?,?,?)", (blank, "2026-06-01", "listed", 1600, "5039231", now))
        conn.commit()
    return ids, {"b1": b1, "b2": b2, "blank": blank}


def _counts(repo):
    with closing(repo._conn()) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("listings", "buildings", "units", "property_history", "decision_log")}


def test_the_dry_run_reports_and_writes_nothing(repo):
    _seed(repo)
    _legacy_db(repo)
    before = _counts(repo)
    with closing(repo._conn()) as conn:
        rep = df.run_g16_migration(conn, dry_run=True)
    assert rep["dry_run"] and rep["buildings"]["merged"] == 1 and len(rep["retired"]) == 1
    assert _counts(repo) == before
    assert df.G16_MARKER not in repo.get_settings()


def test_the_migration_merges_splits_links_retires_and_keeps_every_row(repo):
    _seed(repo)
    ids, ref = _legacy_db(repo)
    weights = {p.key: p.weight for p in repo.list_preferences()}
    before = _counts(repo)
    with closing(repo._conn()) as conn:
        rep = df.run_g16_migration(conn)
        facts = {r["id"]: r for r in conn.execute(
            "SELECT l.id, l.unit_id, l.status, l.first_seen_at, l.se_listing_id, u.building_id, u.unit_number, "
            "u.provisional FROM listings l LEFT JOIN units u ON u.id = l.unit_id")}
        merged = conn.execute("SELECT merged_into FROM buildings WHERE id = ?", (ref["b2"],)).fetchone()["merged_into"]
        blank_history = conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (ref["blank"],)).fetchone()[0]

    assert rep["buildings"]["merged"] == 1 and merged == ref["b1"]          # one building, row kept
    assert facts[ids["noA"]]["building_id"] == ref["b1"] == facts[ids["unit1"]]["building_id"]
    assert facts[ids["noA"]]["unit_id"] != facts[ids["noB"]]["unit_id"]       # the shared '' unit split
    assert facts[ids["noA"]]["provisional"] == 1 and facts[ids["noA"]]["unit_number"] == "~5039231"
    assert blank_history == 1                                                 # history copied, not moved
    assert facts[ids["unlinked"]]["unit_id"] is not None
    assert facts[ids["stub"]]["status"] == "rejected" and facts[ids["stub"]]["unit_id"] is None
    assert repo.latest_reject_reason(ids["stub"]).startswith("Data hygiene (G16)")
    assert {p.key: p.weight for p in repo.list_preferences()} == weights     # no weight moved
    assert all(f["first_seen_at"] for f in facts.values())
    assert facts[ids["noB"]]["se_listing_id"] == "5039299"
    after = _counts(repo)
    assert after["listings"] == before["listings"]
    assert after["buildings"] == before["buildings"] + 1                     # +1: the unlinked row's building
    assert after["property_history"] >= before["property_history"]          # nothing deleted (I6)
    assert df.G16_MARKER in repo.get_settings()
    with closing(repo._conn()) as conn:
        assert df.run_g16_migration(conn) == {"gated": True, "changed": 0}       # once only


def test_startup_runs_it_once_with_a_backup_and_the_pages_render(repo, monkeypatch):
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    r = services.Repository()
    _seed(r)
    ids, _ = _legacy_db(r)
    from nest.web.app import app
    with TestClient(app) as c:
        assert c.get("/duplicates", headers=HTML).status_code == 200
        page = c.get(f"/listings/{ids['unit1']}", headers=HTML)
        assert page.status_code == 200
    assert df.G16_MARKER in r.get_settings()
    entries = [d for d in r.list_decisions() if d.event_type == "migration" and d.summary.startswith("G16")]
    assert len(entries) == 1 and "Safety backup first" in entries[0].summary


# --- regressions from the adversarial review (each reproduced before its fix) -----------
def test_review1_a_listing_of_unknown_place_never_bridges_two_boroughs(repo):
    _seed(repo)
    services.ingest_capture(repo, "https://streeteasy.com/for-rent/nyc", "s", "search", _page(
        _card("https://streeteasy.com/building/100-broadway-new_york/2", "100 Broadway #2", 3000),
        _card("https://streeteasy.com/rental/5551000", "100 Broadway #2", 3100, hood="Hudson Yards"),
        _card("https://streeteasy.com/building/100-broadway-brooklyn/2", "100 Broadway #2", 2950)))
    assert normalize.locality("https://streeteasy.com/rental/5551000", "Hudson Yards") == ""   # the bridge
    ids = [repo.get_listing_by_url(u).id for u in (
        "https://streeteasy.com/building/100-broadway-new_york/2", "https://streeteasy.com/rental/5551000",
        "https://streeteasy.com/building/100-broadway-brooklyn/2")]
    info = services.compute_dedup(repo)
    assert not any(ids[0] in f and ids[2] in f for f in info["folds"])        # Manhattan != Brooklyn
    assert not info["folds"]                                                  # unconfirmed building: no fold
    rows = services.ranked_grouped(repo, statuses=["active"])
    assert len(rows) == 3                                                     # three cards


def test_review1_an_address_alone_never_joins_a_keyed_building(repo):
    with closing(repo._conn()) as conn:
        b1, u1 = df.ensure_building_unit(conn, "https://streeteasy.com/building/992-broadway-bayonne/1",
                                         "992 Broadway #1", neighborhood="Bayonne")
        b2, u2 = df.ensure_building_unit(conn, None, "992 Broadway #1", neighborhood="Hudson Yards")
        conn.commit()
    assert b2 != b1 and u2 != u1


def test_review2_one_unit_number_in_two_buildings_is_not_one_apartment():
    a = L(id=1, address="", neighborhood="Bayonne", bedrooms=1, rent=1800)
    b = L(id=2, address="", neighborhood="Bayonne", bedrooms=1, rent=1800)
    level, _, _ = dedup.dup_confidence(a, b, is_fallback=True, fa=F(unit="1", bld=7), fb=F(unit="1", bld=8))
    assert level != "high"
    res = dedup.cluster([a, b], facts={1: F(unit="1", bld=7), 2: F(unit="1", bld=8)})
    assert res["folds"] == []


def test_review3_a_key_held_before_the_migration_never_breaks_it(repo):
    _seed(repo)
    now = utcnow_iso()
    with closing(repo._conn()) as conn:
        a = conn.execute("INSERT INTO buildings (slug, address, address_key, locality, created_at, updated_at) "
                         "VALUES ('the-solis', '558 communipaw avenue', '558 communipaw avenue|jersey city', "
                         "'jersey city', ?, ?)", (now, now)).lastrowid
        b = conn.execute("INSERT INTO buildings (slug, address, created_at, updated_at) VALUES "
                         "('558-communipaw-avenue-jersey_city', '558 communipaw avenue', ?, ?)", (now, now)).lastrowid
        ua = conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?, '205', ?)", (a, now)).lastrowid
        for hood in ("Bayonne", "McGinley Square"):              # conflicting evidence -> recomputes to ''
            conn.execute("INSERT INTO listings (address, neighborhood, rent, url, attributes, status, created_at, unit_id) "
                         "VALUES ('558 Communipaw Avenue #205', ?, 1892, '', '{}', 'active', ?, ?)", (hood, now, ua))
        conn.commit()
        rep = df.run_g16_migration(conn)                         # used to raise UNIQUE constraint failed
        merged = conn.execute("SELECT merged_into FROM buildings WHERE id = ?", (b,)).fetchone()["merged_into"]
    assert rep["changed"] and merged == a


def test_review4_a_rejected_card_rent_is_never_shown_as_now(repo):
    _seed(repo)
    url = "https://streeteasy.com/building/7-maple-st-bayonne/8"
    _capture(repo, _card(url, "7 Maple Street #8", 3500))
    l = repo.get_listing_by_url(url)
    l.attributes["rent_source"] = "detail"
    repo.update_listing(l)
    _capture(repo, _card(url, "7 Maple Street #8", 3200))
    from nest.web.app import _rent_history
    obs = _obs(repo, l.id)
    assert obs[0]["rent"] == 3500 and obs[0]["fields"]["seen_rent"] == 3200
    assert [h["rent"] for h in _rent_history(obs)] == [3500]                 # "now" is the held rent


def test_review5_a_half_bath_is_read_and_never_splits_an_apartment():
    from nest.sources import se_parser
    rows = se_parser.parse_page(_page(_card("https://streeteasy.com/building/8-x-st-bayonne/1",
                                            "8 X Street #1", 2000, baths="1.5")),
                                SEARCH_URL, "search")
    assert rows[0]["baths"] == 1.5
    assert not dedup.full_baths_differ(1, 1.5) and dedup.full_baths_differ(1, 2)


def test_review6_a_replayed_archive_page_does_not_move_last_seen(repo, monkeypatch):
    _seed(repo)
    url = "https://streeteasy.com/building/6-birch-st-bayonne/7"
    monkeypatch.setattr(se_detail, "parse_detail", _fake_detail(2200, 600))
    services.ingest_capture(repo, url, "t", "detail", "<html></html>")
    with closing(repo._conn()) as conn:
        conn.execute("UPDATE listings SET last_seen_at = '2026-06-01T00:00:00+00:00' WHERE url = ?", (url,))
        conn.commit()
        df.ingest_detail(conn, url, "<html></html>")                         # live=False: a replay
        conn.commit()
        last = conn.execute("SELECT last_seen_at FROM listings WHERE url = ?", (url,)).fetchone()[0]
    assert last == "2026-06-01T00:00:00+00:00"


def test_review7_a_building_name_slug_names_no_place():
    for slug in ("one-madison", "the-harrison", "the-belmont", "the-greenville"):
        assert normalize.locality(f"https://streeteasy.com/building/{slug}/2") == ""
    assert normalize.locality("https://streeteasy.com/building/one-madison/2", "Flatiron") == "manhattan"


def test_review8_unknown_brokers_are_not_called_different():
    a = L(id=1, address="20 Main Street", bedrooms=1, rent=2000)
    b = L(id=2, address="20 Main Street", bedrooms=1, rent=2000)
    _, why, _ = dedup.dup_confidence(a, b, fa=F(), fb=F())
    assert "different brokers" not in why[0] and "broker not known" in why[0]


def test_review9_recapturing_a_linked_listing_mints_no_unit(repo, monkeypatch):
    _seed(repo)
    url = "https://streeteasy.com/building/4317-bergen-turnpike-north_bergen/rental/4952448"

    def parse(html, u):
        out = _fake_detail(1950, None, listing_id="4952448")(html, u)
        out.update(address="4317 Bergen Turnpike", unit=None)
        return out
    monkeypatch.setattr(se_detail, "parse_detail", parse)
    services.ingest_capture(repo, url, "t", "detail", "<html></html>")
    with closing(repo._conn()) as conn:
        before = conn.execute("SELECT COUNT(*) FROM units").fetchone()[0]
    services.ingest_capture(repo, url, "t", "detail", "<html></html>")
    with closing(repo._conn()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM units").fetchone()[0] == before
        assert conn.execute("SELECT COUNT(*) FROM units WHERE unit_number = ''").fetchone()[0] == 0


def test_review10_blank_units_split_before_buildings_merge(repo):
    _seed(repo)
    now = utcnow_iso()
    with closing(repo._conn()) as conn:
        a = conn.execute("INSERT INTO buildings (slug, address, created_at, updated_at) VALUES "
                         "('20-gate-street-bayonne', '20 gate street', ?, ?)", (now, now)).lastrowid
        b = conn.execute("INSERT INTO buildings (slug, address, created_at, updated_at) VALUES "
                         "('rental-111', '20 gate street', ?, ?)", (now, now)).lastrowid
        blank_a = conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?, '', ?)", (a, now)).lastrowid
        blank_b = conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?, '', ?)", (b, now)).lastrowid
        mine = conn.execute("INSERT INTO listings (address, neighborhood, rent, url, attributes, status, created_at, unit_id) "
                            "VALUES ('20 Gate Street', 'Bayonne', 1700, 'https://streeteasy.com/rental/111', '{}', 'active', ?, ?)",
                            (now, blank_b)).lastrowid
        for n in (1, 2):
            conn.execute("INSERT INTO listings (address, neighborhood, rent, url, attributes, status, created_at, unit_id) "
                         "VALUES ('20 Gate Street', 'Bayonne', 1750, ?, '{}', 'active', ?, ?)",
                         (f"https://streeteasy.com/building/20-gate-street-bayonne/rental/{900 + n}", now, blank_a))
        conn.execute("INSERT INTO property_history (unit_id, event_date, event_type, price, source_listing_ref, created_at) "
                     "VALUES (?, '2026-05-01', 'listed', 1700, '111', ?)", (blank_b, now))
        conn.commit()
        rep = df.run_g16_migration(conn)
        uid = conn.execute("SELECT unit_id FROM listings WHERE id = ?", (mine,)).fetchone()[0]
        got = conn.execute("SELECT COUNT(*) FROM property_history WHERE unit_id = ?", (uid,)).fetchone()[0]
    assert rep["blank_units"]["history_unattributed"] == 0 and got == 1     # its own history followed it
