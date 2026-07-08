"""Scoring engine — explainability, deal-breaker gating, partial credit.

These test the engine directly (listing + preferences + config), no database.
"""
from nest.models import Listing, Preference
from nest.scoring import get_engine
from nest.scoring.weighted_rule_scorer import WeightedRuleScorer

CONFIG = {"budget_max": 3800, "income_annual": 120000, "has_guarantor": False, "walkup_floor_limit": 5}


def prefs():
    return [
        Preference(key="within_budget", label="Rent within budget", tier="must", weight=5.0,
                   params={"mode": "condition", "cond": {"kind": "num_lte", "field": "rent", "value_from": "budget_max"}}),
        Preference(key="laundry", label="Laundry", tier="must", weight=4.0,
                   params={"mode": "category", "field": "laundry", "good": ["in_unit"], "ok": ["in_building"]}),
        Preference(key="near_subway", label="Near subway", tier="nice", weight=3.0,
                   params={"mode": "condition", "cond": {"kind": "num_lte", "field": "subway_walk_min", "value": 10}}),
        Preference(key="high_walkup", label="5th-floor+ walk-up", tier="deal_breaker", weight=0.0,
                   params={"mode": "condition", "cond": {"kind": "rule", "rule": "high_walkup"}}),
    ]


def test_engine_is_registered():
    assert isinstance(get_engine("weighted_rule_v0"), WeightedRuleScorer)


def test_well_documented_listing_scores_high_but_never_a_literal_100():
    # G13 shrinkage: a listing that satisfies every KNOWN factor scores high, approaching but
    # NEVER reaching a literal 100 (we can never be 100% certain) — the fake-100 fix.
    listing = Listing(rent=3000, laundry="in_unit", walkup_or_elevator="elevator",
                      attributes={"subway_walk_min": 5})
    result = get_engine("weighted_rule_v0").score(listing, prefs(), CONFIG)
    assert 88 <= result.total < 100.0
    assert result.blocked is False


def test_score_is_explainable_every_dimension_has_a_line():
    listing = Listing(rent=3000, laundry="in_building", attributes={"subway_walk_min": 12})
    result = get_engine("weighted_rule_v0").score(listing, prefs(), CONFIG)
    keys = {d.key for d in result.breakdown}
    assert {"within_budget", "laundry", "near_subway", "high_walkup"} <= keys
    # earned must equal the sum of per-dimension earned points (fully traceable).
    earned = sum(d.earned for d in result.breakdown)
    assert abs(earned - result.metrics["earned"]) < 0.01


def test_partial_credit_for_in_building_laundry():
    listing = Listing(rent=3000, laundry="in_building", attributes={"subway_walk_min": 5})
    result = get_engine("weighted_rule_v0").score(listing, prefs(), CONFIG)
    laundry_dim = next(d for d in result.breakdown if d.key == "laundry")
    assert laundry_dim.earned == 2.0  # half of weight 4
    assert laundry_dim.state == "ok"


def test_deal_breaker_blocks_but_still_scores():
    listing = Listing(rent=2700, laundry="in_unit", walkup_or_elevator="walkup", floor=5,
                      attributes={"subway_walk_min": 5})
    result = get_engine("weighted_rule_v0").score(listing, prefs(), CONFIG)
    assert result.blocked is True
    # It is not hidden — it still has a fit number and a triggered explanation.
    assert result.total > 0
    db_dim = next(d for d in result.breakdown if d.key == "high_walkup")
    assert db_dim.state == "triggered"
    assert any(f["code"] == "dealbreaker_high_walkup" for f in result.flags)


def test_over_budget_must_unmet_flag():
    listing = Listing(rent=5000, laundry="in_unit", attributes={"subway_walk_min": 5})
    result = get_engine("weighted_rule_v0").score(listing, prefs(), CONFIG)
    assert any(f["code"] == "must_unmet_within_budget" for f in result.flags)


def test_missing_data_is_unknown_not_penalized_as_bad():
    # subway walk minutes unknown -> that dimension is 'unknown', not counted as failed.
    listing = Listing(rent=3000, laundry="in_unit")
    result = get_engine("weighted_rule_v0").score(listing, prefs(), CONFIG)
    subway_dim = next(d for d in result.breakdown if d.key == "near_subway")
    assert subway_dim.state == "unknown"
    assert subway_dim.earned == 0.0
