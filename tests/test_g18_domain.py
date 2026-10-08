"""G18 S3 — the two domain-rule corrections and the negation-aware intake parsers.

(a) §3.8 / D13: the high walk-up deal-breaker is tri-state; unknown reads "could not verify",
    never "clear" — on the breakdown and on the Compare page.
(b) §3.9 / D21: the NYC-law flags (deposit cap, application-fee cap, FARE broker fee) and the
    DHCR wording apply only in the five boroughs; an unknown locality keeps the old behaviour.
(c) §3.10 / D15: paste.py, streeteasy.py and capture.py read negatives as negatives.

Pure tests: no database, no network.
"""
import json

import pytest

from nest import normalize
from nest.domain import nyc_rules
from nest.enrichment.note_evidence import LABEL_RENT_STAB
from nest.models import Listing, Preference
from nest.scoring import get_engine
from nest.sources import get_source
from nest.sources.capture import BrowserCaptureSource
from nest.sources.intake_reader import amenity_facts, laundry_value, read_text
from nest.sources.paste import PasteParseSource
from nest.sources.streeteasy import _laundry, map_parsed
from nest.web import chips

CONFIG = {"budget_max": 3800, "income_annual": 120000, "has_guarantor": False, "walkup_floor_limit": 5}

WALKUP_PREF = Preference(key="high_walkup", label="5th-floor+ walk-up", tier="deal_breaker", weight=0.0,
                         params={"mode": "condition", "cond": {"kind": "rule", "rule": "high_walkup"}})
PREFS = [
    Preference(key="within_budget", label="Rent within budget", tier="must", weight=5.0,
               params={"mode": "condition", "cond": {"kind": "num_lte", "field": "rent",
                                                     "value_from": "budget_max"}}),
    WALKUP_PREF,
]


def _codes(flags):
    return {f["code"] for f in flags}


def _score(listing):
    return get_engine("weighted_rule_v0").score(listing, PREFS, CONFIG)


# =========================================================================== #
#  (a) the high walk-up deal-breaker, made honest (D13)                       #
# =========================================================================== #
@pytest.mark.parametrize("kind, floor, expected", [
    # 1. an elevator building is never a high walk-up, whatever we know of the floor
    ("elevator", None, False), ("elevator", 9, False), ("elevator", 1, False),
    # 2. a known floor below the limit can never be a 5th-floor walk-up, whatever the type
    ("unknown", 4, False), ("unknown", 1, False), ("walkup", 2, False), ("walkup", 4, False),
    ("unknown", 0, False),
    # 3. a walk-up at or above the limit
    ("walkup", 5, True), ("walkup", 6, True), ("walkup", 12, True),
    # 4. everything else is UNKNOWN (it used to read False -> "Clear")
    ("walkup", None, None), ("unknown", None, None), ("unknown", 6, None), ("", 7, None),
    (None, None, None),
])
def test_is_high_walkup_is_tri_state(kind, floor, expected):
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator=kind, floor=floor), CONFIG) is expected


def test_high_walkup_order_elevator_first_then_low_floor():
    # the order matters: an elevator with no floor is False (step 1), a 3rd floor of unknown
    # type is False (step 2), a walk-up of unknown floor is None (step 4)
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="elevator"), CONFIG) is False
    assert nyc_rules.is_high_walkup(Listing(floor=3), CONFIG) is False
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup"), CONFIG) is None


def test_high_walkup_honours_the_configured_limit_and_survives_a_bad_one():
    four = dict(CONFIG, walkup_floor_limit=4.0)          # the settings form stores a float
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup", floor=4), four) is True
    assert nyc_rules.is_high_walkup(Listing(floor=3), four) is False
    assert nyc_rules.is_high_walkup(Listing(floor=4), four) is None
    for bad in (None, "", "five", True):
        cfg = dict(CONFIG, walkup_floor_limit=bad)       # falls back to the default limit (5)
        assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup", floor=5), cfg) is True
        assert nyc_rules.is_high_walkup(Listing(floor=4), cfg) is False
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup", floor=5)) is True   # no config


def test_a_boolean_floor_is_not_a_floor():
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup", floor=True), CONFIG) is None


def test_check_rule_passes_unknown_through():
    assert nyc_rules.check_rule("high_walkup", Listing(), CONFIG) is None
    assert nyc_rules.check_rule("high_walkup", Listing(walkup_or_elevator="walkup", floor=6), CONFIG) is True


def test_unknown_walkup_reads_could_not_verify_and_the_fit_does_not_move():
    unknown = _score(Listing(rent=3000))
    known_clear = _score(Listing(rent=3000, floor=2))
    dim = next(d for d in unknown.breakdown if d.key == "high_walkup")
    assert dim.state == "unknown" and "Could not check" in dim.detail
    assert "dealbreaker_unknown_high_walkup" in _codes(unknown.flags)
    assert unknown.blocked is False
    clear = next(d for d in known_clear.breakdown if d.key == "high_walkup")
    assert clear.state == "clear" and "dealbreaker_unknown_high_walkup" not in _codes(known_clear.flags)
    # deal-breakers carry no weight: the honest "unknown" moves no fit
    assert unknown.total == known_clear.total and unknown.metrics["fit"] == known_clear.metrics["fit"]


def test_w4013_shape_a_6th_floor_walk_up_is_blocked():
    # "6th floor walk up. No elevator." once read into the columns
    res = _score(Listing(rent=2500, walkup_or_elevator="walkup", floor=6))
    assert res.blocked is True and "dealbreaker_high_walkup" in _codes(res.flags)


def test_w4040_shape_a_first_floor_unit_of_unknown_type_reads_clear():
    res = _score(Listing(rent=2500, floor=1))
    dim = next(d for d in res.breakdown if d.key == "high_walkup")
    assert dim.state == "clear" and res.blocked is False


def _compare_cells(listings_and_scores):
    from nest.web.app import _compare_view

    rows = [{"listing": l, "score": s, "commute": {}} for l, s in listings_and_scores]
    view = _compare_view(rows)
    return next(d for d in view["dims"] if d["label"] == "Deal-breaker")["cells"]


def test_compare_deal_breaker_cell_says_unverified_when_unknown():
    blocked_l = Listing(id=1, rent=2500, walkup_or_elevator="walkup", floor=6)
    unknown_l = Listing(id=2, rent=2500)
    clear_l = Listing(id=3, rent=2500, walkup_or_elevator="elevator")
    unscored_l = Listing(id=4, rent=2500)
    cells = _compare_cells([(blocked_l, _score(blocked_l)), (unknown_l, _score(unknown_l)),
                            (clear_l, _score(clear_l)), (unscored_l, None)])
    assert [c["text"] for c in cells] == ["BLOCKED", "unverified", "clear", "unknown"]
    assert [c["unknown"] for c in cells] == [False, True, False, True]
    assert not any(c["win"] for c in cells)


def test_compare_blocked_wins_over_another_unknown_deal_breaker():
    # blocked by one deal-breaker while another is unverified: the cell says BLOCKED
    other = Preference(key="no_window", label="Windowless bedroom", tier="deal_breaker", weight=0.0,
                       params={"mode": "condition", "cond": {"kind": "field_false",
                                                             "field": "has_bedroom_window"}})
    l = Listing(id=1, rent=2500, walkup_or_elevator="walkup", floor=7)
    res = get_engine("weighted_rule_v0").score(l, PREFS + [other], CONFIG)
    assert "dealbreaker_unknown_no_window" in _codes(res.flags) and res.blocked
    assert _compare_cells([(l, res), (Listing(id=2), None)])[0]["text"] == "BLOCKED"


def test_compare_page_renders_unverified(repo):
    from fastapi.testclient import TestClient

    from conftest import safe_unlink_db
    from nest import config, services
    from nest.web.app import app

    safe_unlink_db(config.DB_PATH)
    with TestClient(app) as client:
        from nest.repository import Repository

        r = Repository()
        a = r.add_listing(Listing(title="Unknown building", rent=2500, status="active"))
        b = r.add_listing(Listing(title="Sixth-floor walk-up", rent=2600, status="active",
                                  walkup_or_elevator="walkup", floor=6))
        services.rescore_all(r, reason="test")
        html = client.get(f"/compare?ids={a},{b}").text
    # the seeded deal-breakers are all unknown for the first listing: never "clear"
    row = html[html.index("Deal-breaker</td>"):html.index("</tr>", html.index("Deal-breaker</td>"))]
    assert '<span class="cval">unverified</span>' in row and '<span class="cval">BLOCKED</span>' in row
    assert ">clear<" not in row


# =========================================================================== #
#  (b) NYC-law flags only in the five boroughs (D21)                          #
# =========================================================================== #
@pytest.mark.parametrize("url, hood, expected", [
    (None, "East Harlem", True), (None, "Upper West Side", True), (None, "Park Slope, Brooklyn", True),
    (None, "Astoria", True), (None, "Riverdale", True), (None, "St. George", True),
    (None, "Manhattan", True), (None, "Staten Island", True),
    ("https://streeteasy.com/building/1208-50-street-north_bergen/1", None, False),
    ("https://streeteasy.com/building/500-main-street-brooklyn/2a", "Union City", True),   # slug first
    (None, "Union City", False), (None, "West New York", False), (None, "McGinley Square", False),
    (None, "Jersey City", False), (None, "Hoboken", False), (None, "Fort Lee", False),
    (None, "", None), (None, None, None), (None, "Somewhere Unmapped", None),
    ("https://streeteasy.com/building/the-solis/4e", None, None),   # a building-name slug names no place
])
def test_in_five_boroughs_rests_on_g16_locality(url, hood, expected):
    assert normalize.in_five_boroughs(url, hood) is expected


def test_the_borough_set_is_exactly_the_five():
    assert normalize.NYC_BOROUGHS == {"manhattan", "brooklyn", "queens", "bronx", "staten island"}


def _costly(**kw):
    # 1.5 months' deposit, a $50 application fee, a $3,000 broker fee she did not hire
    base = dict(rent=2000, security_deposit=3000, application_fee=50, tenant_broker_fee=3000,
                tenant_hired_broker=False, is_no_fee=False)
    base.update(kw)
    return Listing(**base)


NYC_LAW = {"deposit_over_cap", "application_fee_high", "broker_fee_fare"}


def test_new_jersey_listing_raises_no_nyc_law_flag_but_keeps_its_facts():
    nj = _costly(neighborhood="Union City")
    a = nyc_rules.assess_listing(nj, CONFIG)
    assert not (NYC_LAW & _codes(a["flags"]))
    assert "broker_fee_self_hired" not in _codes(a["flags"])
    assert a["has_red_flag"] is False
    up = a["upfront_cost"]
    # the facts still count toward the move-in total — the broker fee too (no FARE Act there)
    assert up["security_deposit"] == 3000 and up["application_fee"] == 50
    assert up["legitimate_broker_fee"] == 3000 and up["contested_broker_fee"] == 0
    assert up["total"] == 2000 + 3000 + 50 + 3000
    assert a["lease_cost"]["nonrefundable_fees"] == 50 + 3000


def test_the_same_listing_in_a_borough_raises_all_three():
    nyc = _costly(neighborhood="Astoria")
    a = nyc_rules.assess_listing(nyc, CONFIG)
    assert NYC_LAW <= _codes(a["flags"])
    assert a["upfront_cost"]["legitimate_broker_fee"] == 0 and a["upfront_cost"]["contested_broker_fee"] == 3000
    assert a["upfront_cost"]["total"] == 2000 + 3000 + 50


def test_an_unknown_locality_keeps_todays_behaviour():
    a = nyc_rules.assess_listing(_costly(), CONFIG)            # no url, no neighborhood
    assert NYC_LAW <= _codes(a["flags"])
    assert a["upfront_cost"]["legitimate_broker_fee"] == 0
    assert nyc_rules.in_five_boroughs(_costly()) is None and nyc_rules.nyc_law_applies(_costly())


def test_new_jersey_url_slug_alone_is_enough():
    nj = _costly(url="https://streeteasy.com/building/1208-50-street-north_bergen/1")
    assert not (NYC_LAW & _codes(nyc_rules.assess_listing(nj, CONFIG)["flags"]))


def test_self_hired_broker_fee_is_owed_everywhere():
    for hood in ("Union City", "Astoria", ""):
        l = _costly(neighborhood=hood, tenant_hired_broker=True)
        assert nyc_rules.legitimate_broker_fee(l) == 3000
    # the FARE-Act wording of the self-hired note is NYC-only too
    assert "broker_fee_self_hired" in _codes(nyc_rules.assess_listing(
        _costly(neighborhood="Astoria", tenant_hired_broker=True), CONFIG)["flags"])
    assert "broker_fee_self_hired" not in _codes(nyc_rules.assess_listing(
        _costly(neighborhood="Union City", tenant_hired_broker=True), CONFIG)["flags"])


def test_non_law_flags_still_fire_outside_nyc():
    stub = Listing(rent=2000, neighborhood="Union City", notes="A $300 administrative fee applies.")
    codes = _codes(nyc_rules.assess_listing(stub, CONFIG)["flags"])
    assert "fees_unverified" in codes and "disguised_fee" in codes


def test_fee_flags_name_the_fare_act_only_in_nyc():
    """VERIFY V4-7 (D21): the FARE Act is an NYC law, so its name leaves the fees_unverified and
    disguised_fee copy outside the five boroughs; inside (or unknown) the copy is unchanged."""
    def msgs(hood):
        stub = Listing(rent=2000, neighborhood=hood, notes="A $300 administrative fee applies.")
        return {f["code"]: f["message"] for f in nyc_rules.assess_listing(stub, CONFIG)["flags"]}
    nj, nyc = msgs("Jersey City"), msgs("Astoria")
    assert "FARE" not in nj["fees_unverified"] and "check the broker fee, security deposit" in nj["fees_unverified"]
    assert "FARE" not in nj["disguised_fee"] and "Some listings relabel a broker fee" in nj["disguised_fee"]
    assert "check the FARE-Act broker fee, security deposit" in nyc["fees_unverified"]
    assert "Since the FARE Act, some listings relabel" in nyc["disguised_fee"]


def test_an_unknown_fee_stays_unknown_outside_nyc():
    nj = Listing(rent=2000, neighborhood="Hoboken")             # nothing known
    up = nyc_rules.upfront_cost(nj)
    assert up["legitimate_broker_fee"] == 0 and "broker_fee" in up["unknown_components"]


SIGNAL = {"units": "42", "as_of": "2023", "source": "DHCR Rent Stabilized Building List",
          "note": "confirm the specific unit with DHCR."}


def test_dhcr_building_signal_is_not_shown_outside_nyc():
    nj = Listing(neighborhood="West New York", attributes={"rentstab_building_signal": SIGNAL})
    assert chips.chip_states(nj)["rent_stab"]["state"] == "unknown"
    for hood in ("Washington Heights", ""):                     # a borough, or unknown: as before
        l = Listing(neighborhood=hood, attributes={"rentstab_building_signal": SIGNAL})
        assert chips.chip_states(l)["rent_stab"]["state"] == "likely"
    # a unit-level value is the listing's own and is shown everywhere
    assert chips.chip_states(Listing(neighborhood="West New York",
                                     is_rent_stabilized=True))["rent_stab"]["state"] == "yes"


def test_text_rent_stab_label_drops_dhcr_outside_nyc():
    assert nyc_rules.rent_stab_text_label(Listing(neighborhood="Astoria")) == LABEL_RENT_STAB
    assert nyc_rules.rent_stab_text_label(Listing()) == LABEL_RENT_STAB
    outside = nyc_rules.rent_stab_text_label(Listing(neighborhood="Jersey City"))
    assert "DHCR" not in outside and outside.startswith("listing says rent-stabilized")
    assert nyc_rules.dhcr_applies(Listing(neighborhood="Jersey City")) is False


# =========================================================================== #
#  (c) the old intake parsers read negatives as negatives (D15)               #
# =========================================================================== #
def _paste(text):
    out = PasteParseSource().build({"text": text})
    out.pop("notes", None)
    out.pop("source", None)
    return out


def test_paste_pins():
    assert _paste("No elevator") == {"walkup_or_elevator": "walkup"}           # never "elevator"
    assert _paste("No laundry in building") == {"laundry": "none"}             # never in_building
    assert "laundry" not in _paste("no washer/dryer")                          # never in_unit
    assert "laundry" not in _paste("Open house in unit 4B on Sunday")          # a unit, not laundry
    assert _paste("not rent stabilized") == {"is_rent_stabilized": False}      # never True
    assert "floor" not in _paste("1st floor commercial space")                 # not the unit's floor
    assert "floor" not in _paste("Residents enjoy a second-floor lounge")
    assert "floor" not in _paste("Renovated 2nd floor kitchen")


def test_paste_still_reads_plain_positives():
    got = _paste("Sunny 2BR, $2,800/mo. No fee. Rent stabilized. 4th floor walk-up. "
                 "Laundry room in the basement. 1,000 sq ft.")
    assert got["rent"] == 2800 and got["is_no_fee"] is True and got["tenant_broker_fee"] == 0.0
    assert got["is_rent_stabilized"] is True and got["walkup_or_elevator"] == "walkup"
    assert got["floor"] == 4 and got["laundry"] == "in_building" and got["sqft"] == 1000
    assert _paste("Washer/dryer in unit. Elevator building.")["laundry"] == "in_unit"
    assert _paste("9th floor apartment in an elevator building") == {"walkup_or_elevator": "elevator",
                                                                      "floor": 9}


def test_paste_broker_fee():
    assert _paste("Broker fee: $3,000") == {"tenant_broker_fee": 3000.0, "is_no_fee": False}
    assert _paste("Broker fee: none") == {"tenant_broker_fee": 0.0, "is_no_fee": True}   # was "has fee"
    assert _paste("A broker fee applies") == {"is_no_fee": False}          # stated, amount unknown
    assert _paste("NO BROKER FEE!!") == {"tenant_broker_fee": 0.0, "is_no_fee": True}
    assert _paste("Co-brokers welcome") == {}


def test_paste_leaves_hedges_and_building_only_claims_blank():
    assert "walkup_or_elevator" not in _paste("Elevator building (if applicable)")
    assert "is_rent_stabilized" not in _paste("A rent-stabilized building")   # unit not stated (D8)


def test_paste_keeps_the_text_and_never_invents_rent():
    out = PasteParseSource().build({"text": "No elevator"})
    assert out["notes"] == "No elevator" and out["source"] == "paste" and "rent" not in out


def test_paste_route_prefills_walkup_for_no_elevator(client_paste):
    html = client_paste.post("/intake/paste", data={"text": "No elevator. 5th floor."}).text
    assert 'value="walkup" selected' in html and 'value="elevator" selected' not in html


@pytest.fixture
def client_paste():
    from fastapi.testclient import TestClient

    from conftest import safe_unlink_db
    from nest import config
    from nest.web.app import app

    safe_unlink_db(config.DB_PATH)
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("value, expected", [
    ("No laundry in building", "none"), ("no washer/dryer", None), ("in unit 4B", None),
    ("In Unit", "in_unit"), ("IN_UNIT", "in_unit"), ("In-unit washer/dryer", "in_unit"),
    ("In Building", "in_building"), ("Laundry in building", "in_building"), ("on-site", "in_building"),
    ("Laundry room", "in_building"), ("Washer/Dryer", "in_unit"), ("Laundry located 1.5 blocks away", "none"),
    ("W/D hookups", None), ("", None), (None, None), ("Yes", None),
])
def test_streeteasy_laundry_field(value, expected):
    assert _laundry(value) == expected
    assert laundry_value(value) == expected


def test_map_parsed_laundry_and_amenity_pins():
    got = map_parsed({"capture_kind": "detail", "laundry": "No laundry in building",
                      "amenities": ["No elevator", "no washer/dryer", "No dishwasher"]})
    assert got["laundry"] == "none"
    assert got["walkup_or_elevator"] == "walkup"
    assert got["attributes"]["dishwasher"] is False
    neg = map_parsed({"capture_kind": "detail", "amenities": ["no washer/dryer"]})
    assert "laundry" not in neg


def test_map_parsed_still_maps_streeteasy_slugs():
    got = map_parsed({"capture_kind": "detail",
                      "amenities": ["elevator", "dishwasher", "washer_dryer", "laundry", "live_in_super"]})
    assert got["walkup_or_elevator"] == "elevator" and got["laundry"] == "in_unit"
    assert got["attributes"]["dishwasher"] is True
    assert got["attributes"]["amenities"][:3] == ["elevator", "dishwasher", "washer_dryer"]
    # a bare 'laundry' slug sets nothing here (G15.3 derives it, with provenance)
    assert "laundry" not in map_parsed({"capture_kind": "detail", "amenities": ["laundry"]})


def test_map_parsed_laundry_field_wins_over_amenities():
    got = map_parsed({"capture_kind": "detail", "laundry": "Laundry in building",
                      "amenities": ["washer_dryer"]})
    assert got["laundry"] == "in_building"


def test_amenity_labels_that_disagree_leave_the_field_unknown():
    assert amenity_facts(["Elevator", "No elevator"]) == {}
    assert amenity_facts(["Dishwasher", "No dishwasher"]) == {}
    assert amenity_facts(["No laundry", "Washer/Dryer"]) == {}
    # two positive laundry readings are not a contradiction: the more specific stands
    assert amenity_facts(["Laundry Room", "Washer/Dryer"]) == {"laundry": "in_unit"}
    assert amenity_facts(None) == {} and amenity_facts([None, "", 3]) == {}


def _ld(*features):
    return json.dumps([json.dumps({
        "@type": "Apartment", "name": "A place", "offers": {"price": "2500"},
        "amenityFeature": [{"@type": "LocationFeatureSpecification", "name": n, "value": v}
                           for n, v in features],
    })])


def test_capture_jsonld_amenity_pins():
    got = BrowserCaptureSource().build({"url": "https://x", "text": "", "jsonld": _ld(
        ("No elevator", True), ("No laundry in building", True), ("no washer/dryer", True))})
    assert got["walkup_or_elevator"] == "walkup"
    assert got["laundry"] == "none"


def test_capture_jsonld_value_false_is_not_present():
    got = BrowserCaptureSource().build({"url": "https://x", "text": "", "jsonld": _ld(
        ("Elevator", False), ("Dishwasher", "false"), ("Washer/Dryer", 0))})
    assert "walkup_or_elevator" not in got and "laundry" not in got
    assert "dishwasher" not in (got.get("attributes") or {})


def test_capture_jsonld_positives_unchanged():
    got = BrowserCaptureSource().build({"url": "https://x", "text": "", "jsonld": _ld(
        ("Dishwasher", True), ("Elevator", True), ("Laundry in building", True))})
    assert got["laundry"] == "in_building" and got["walkup_or_elevator"] == "elevator"
    assert got["attributes"]["dishwasher"] is True


def test_capture_text_fallback_pins():
    got = BrowserCaptureSource().build({
        "url": "https://x", "jsonld": "",
        "text": "Not rent stabilized. 1st floor commercial space. Residents' second-floor lounge. "
                "Open house in unit 4B.",
    })
    assert got["is_rent_stabilized"] is False
    assert "floor" not in got and "laundry" not in got


def test_get_source_paste_is_the_fixed_parser():
    assert get_source("paste").build({"text": "No elevator"})["walkup_or_elevator"] == "walkup"


def test_read_text_contract():
    assert read_text("") == {} and read_text(None) == {}
    assert read_text("Pet friendly building") == {}                     # inferred readings stay out
    assert read_text("15% broker fee") == {"is_no_fee": False}
    assert read_text("No fee") == {"tenant_broker_fee": 0.0, "is_no_fee": True}
