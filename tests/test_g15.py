"""G15 — "See it & know it": list-page photos + four tri-state attribute chips + DHCR rent-stab.

Load-bearing honesty (I2): every chip is TRI-STATE and a "?" (unknown / unclear / likely) is NEVER
rendered as a "no" — the is_no_fee=False crack G9 fixed must not reappear. DHCR is BUILDING-level and
never writes the unit-level is_rent_stabilized column the scorer reads; pet uses a grounded abstain
band (an ambiguous quote never becomes a confident "No pets"); the interior-first photo reorder is
display-order only; and the boundary red-line holds — no G15 signal moves the fit score or the
top_picks ranking, under BOTH scorers.
"""
import re

import pytest
from starlette.testclient import TestClient

from nest import config, recommend, services
from nest.enrichment import rentstab
from nest.models import Listing
from nest.scoring import get_engine
from nest.scoring.lean_minimal_scorer import DEFAULT_SOFT_AXES
from nest.seed import default_preferences
from nest.vision import present
from nest.web import chips


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)


def _add(repo, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


def _L(**kw):
    return Listing(**kw)


def _pet(value, conf=1.0, quote="pets welcome"):
    return _L(attributes={"llm_features": {"pet_friendly":
              {"value": value, "confidence": conf, "source_quote": quote}}})


def _use_dhcr(monkeypatch, tmp_path, rows):
    out = tmp_path / "rentstab.json"
    rentstab.build_dataset(rows, out_path=out)
    monkeypatch.setattr(rentstab, "_DATASET_PATH", out)
    rentstab.reset_cache()


# --- tri-state honesty: a "?" is never a "no" --------------------------------
def test_elevator_and_laundry_tristate():
    assert chips.chip_states(_L(walkup_or_elevator="elevator"))["elevator"]["state"] == "yes"
    assert chips.chip_states(_L(walkup_or_elevator="walkup"))["elevator"]["state"] == "no"
    assert chips.chip_states(_L(walkup_or_elevator="unknown"))["elevator"]["state"] == "unknown"
    assert chips.chip_states(_L(laundry="in_unit"))["laundry"]["state"] == "yes"
    assert chips.chip_states(_L(laundry="in_building"))["laundry"]["state"] == "yes"
    assert chips.chip_states(_L(laundry="none"))["laundry"]["state"] == "no"
    assert chips.chip_states(_L(laundry="unknown"))["laundry"]["state"] == "unknown"


def test_unknown_is_never_no():
    cs = chips.chip_states(_L())                         # a bare listing: everything unknown
    assert all(c["state"] != "no" for c in cs.values())
    assert cs["elevator"]["state"] == "unknown" and cs["rent_stab"]["state"] == "unknown"
    assert chips.gap_count(cs) == 4                       # all four are capturable gaps, none a "no"


def test_rent_stab_identity_branch_true_false_none():
    assert chips.chip_states(_L(is_rent_stabilized=True))["rent_stab"]["state"] == "yes"
    assert chips.chip_states(_L(is_rent_stabilized=False))["rent_stab"]["state"] == "no"
    assert chips.chip_states(_L(is_rent_stabilized=None))["rent_stab"]["state"] == "unknown"


# --- pet abstain band: an ambiguous grounded reading is never a confident "No pets" ---
def test_pet_abstain_band():
    assert chips.chip_states(_pet(0.9))["pet"]["state"] == "yes"
    assert chips.chip_states(_pet(0.05, quote="no pets"))["pet"]["state"] == "no"
    assert chips.chip_states(_pet(0.45))["pet"]["state"] == "unclear"       # value in (0.4, 0.6)
    assert chips.chip_states(_pet(0.9, conf=0.3))["pet"]["state"] == "unclear"   # low confidence
    assert chips.chip_states(_L())["pet"]["state"] == "unknown"             # never extracted
    for ambiguous in (_pet(0.45), _pet(0.9, conf=0.3)):
        assert chips.chip_states(ambiguous)["pet"]["label"] != "No pets"    # the is_no_fee crack, barred
    assert chips.PET_HIGH == 0.6 and chips.PET_LOW == 0.4 and chips.PET_CONF == 0.6


# --- DHCR: building-level, canonical-address join, never the unit column ------
def test_dhcr_is_building_level_and_never_writes_the_unit_column(repo, monkeypatch, tmp_path):
    _seed(repo)
    _use_dhcr(monkeypatch, tmp_path, [{"address": "100 Sample Avenue", "units": "42", "as_of": "2023"}])
    lid = _add(repo, address="100 Sample Avenue #4B", rent=2000, tenant_broker_fee=0)   # NULL unit
    assert services.backfill_rentstab(repo)["matched"] == 1
    l = repo.get_listing(lid)
    assert l.is_rent_stabilized is None                                    # DHCR NEVER sets the unit column
    sig = (l.attributes or {}).get("rentstab_building_signal")
    assert sig and sig.get("as_of") == "2023" and "DHCR" in sig.get("source", "")   # traceable (I5)
    cs = chips.chip_states(l)
    assert cs["rent_stab"]["state"] == "likely"                            # 'likely (building)', not unit 'yes'
    assert "building" in cs["rent_stab"]["label"].lower()


def test_dhcr_join_is_canonical_address_not_building_slug(repo, monkeypatch, tmp_path):
    # a URL-bearing listing (building_slug would be a StreetEasy slug) still matches on canonical address
    _seed(repo)
    _use_dhcr(monkeypatch, tmp_path, [{"address": "250 Example Street", "units": "18", "as_of": "2023"}])
    lid = _add(repo, address="250 Example St #12", rent=2000, tenant_broker_fee=0,
               url="https://streeteasy.com/building/250-example-st/12")   # building_slug would MISS; address matches
    services.backfill_rentstab(repo)
    assert (repo.get_listing(lid).attributes or {}).get("rentstab_building_signal")


def test_dhcr_no_match_stays_unknown(repo, monkeypatch, tmp_path):
    _seed(repo)
    _use_dhcr(monkeypatch, tmp_path, [{"address": "100 Sample Avenue", "units": "42", "as_of": "2023"}])
    lid = _add(repo, address="999 Nowhere Road", rent=2000, tenant_broker_fee=0)
    services.backfill_rentstab(repo)
    l = repo.get_listing(lid)
    assert not (l.attributes or {}).get("rentstab_building_signal")
    assert chips.chip_states(l)["rent_stab"]["state"] == "unknown"


def test_dhcr_loader_is_offline_and_backfill_idempotent(repo, monkeypatch, tmp_path):
    _seed(repo)
    _use_dhcr(monkeypatch, tmp_path, [{"address": "77 Demonstration Boulevard", "units": "120", "as_of": "2023"}])
    _add(repo, address="77 Demonstration Blvd", rent=2000, tenant_broker_fee=0)
    assert services.backfill_rentstab(repo)["matched"] == 1
    assert services.backfill_rentstab(repo)["matched"] == 0                 # idempotent second pass


def test_rent_stab_filter_stays_unit_strict_excluding_dhcr_likely(repo, monkeypatch, tmp_path):
    _seed(repo)
    _use_dhcr(monkeypatch, tmp_path, [{"address": "100 Sample Avenue", "units": "9", "as_of": "2023"}])
    likely = _add(repo, address="100 Sample Avenue", rent=2000, tenant_broker_fee=0)      # NULL unit
    confirmed = _add(repo, address="200 Confirmed St", rent=2000, tenant_broker_fee=0, is_rent_stabilized=True)
    services.backfill_rentstab(repo)
    ids = {l.id for l in repo.query_listings(rent_stabilized_only=True)}
    assert confirmed in ids and likely not in ids                          # building-level never smuggled in


# --- interior-first reorder: display order only ------------------------------
def test_interior_first_is_order_only_other_stays_front():
    photos = [{"media_id": 1}, {"media_id": 2}, {"media_id": 3}, {"media_id": 4}, {"media_id": 5}]
    room_map = {1: "exterior", 2: "kitchen", 3: "other", 4: "building_common", 5: ""}
    out = present.interior_first(photos, room_map)
    assert [p["media_id"] for p in out] == [2, 3, 5, 1, 4]                  # only exterior/common demoted; stable
    assert sorted(p["media_id"] for p in out) == [1, 2, 3, 4, 5]            # SAME set — never hides/drops a photo


# --- boundary: no G15 signal moves the score, under BOTH scorers -------------
def test_pet_is_not_a_scored_axis():
    assert "pet_friendly" not in DEFAULT_SOFT_AXES                          # display-only, never a soft axis


def test_g15_signals_never_move_the_score_under_both_scorers(repo):
    _seed(repo)
    l = Listing(address="B", rent=2000, tenant_broker_fee=0, laundry="in_unit",
                walkup_or_elevator="elevator", attributes={"subway_walk_min": 5})
    l.id = repo.add_listing(l)
    prefs = repo.list_preferences(active_only=True)
    settings = repo.get_settings()
    for eng_name in ("weighted_rule_v0", "lean_minimal_v1"):
        eng = get_engine(eng_name)
        base = eng.score(l, prefs, settings)
        l2 = repo.get_listing(l.id)
        attrs = dict(l2.attributes or {})
        attrs["rentstab_building_signal"] = {"units": 42, "as_of": "2023", "note": "x"}   # DHCR building
        attrs["llm_features"] = {"pet_friendly": {"value": 0.9, "confidence": 0.9, "source_quote": "pets ok"}}
        attrs["llm_pet_friendly"] = 0.9        # the flat get_field-consumable write (services.py)
        l2.attributes = attrs
        after = eng.score(l2, prefs, settings)
        assert after.total == base.total
        assert after.metrics == base.metrics                               # byte-identical: no chip key leaks in
        assert l2.is_rent_stabilized == l.is_rent_stabilized               # DHCR left the unit column alone


def test_chips_module_imports_nothing_from_scoring_or_recommend():
    src = open(chips.__file__, encoding="utf-8").read()
    for line in src.splitlines():
        s = line.strip()
        if s.startswith(("import ", "from ")):
            assert "scoring" not in s and "recommend" not in s


# --- the surfaces render + the golden 'unknown never renders as no' ----------
@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app
    with TestClient(app) as c:
        yield c


def test_card_unknown_chip_renders_unknown_never_no(repo):
    _seed(repo)
    _add(repo, address="All Unknown St", rent=2000, tenant_broker_fee=0)   # a single all-unknown listing
    from nest.web.app import app
    with TestClient(app) as c:
        html = c.get("/?status=all").text
    assert "chip3 is-unknown" in html                                      # the '?' family renders
    assert "chip3 is-no" not in html                                       # ...and NOT as a known 'no'


def test_thumbnail_only_shows_cover_photo_only_not_one_of_one(repo):
    _seed(repo)
    lid = _add(repo, address="Thumb St", rent=2000, tenant_broker_fee=0,
               attributes={"image": "http://x/thumb.jpg"})                 # search thumbnail, no gallery
    from nest.web.app import app
    with TestClient(app) as c:
        assert "Cover photo only" in c.get("/?status=all").text
        assert c.get("/listings/%d" % lid).status_code == 200


def test_surfaces_render_with_chips(client):
    assert client.get("/").status_code == 200
    assert client.get("/top-picks").status_code == 200
    assert client.get("/welcome").status_code == 200
