"""NYC domain rules (§5) — pure-function tests, no database needed."""
from nest.domain import nyc_rules
from nest.models import Listing

CONFIG = {"budget_max": 3800, "income_annual": 120000, "has_guarantor": False, "walkup_floor_limit": 5}


def _codes(assessment):
    return {f["code"] for f in assessment["flags"]}


def test_broker_fee_fare_flag_when_not_self_hired():
    listing = Listing(rent=3000, tenant_broker_fee=3000, tenant_hired_broker=False)
    a = nyc_rules.assess_listing(listing, CONFIG)
    assert "broker_fee_fare" in _codes(a)
    assert a["has_red_flag"] is True
    # A tenant broker fee she did not agree to is contested, not part of legit upfront cost.
    assert a["upfront_cost"]["contested_broker_fee"] == 3000
    assert a["upfront_cost"]["legitimate_broker_fee"] == 0


def test_self_hired_broker_fee_is_allowed_not_red():
    listing = Listing(rent=3000, tenant_broker_fee=3000, tenant_hired_broker=True)
    a = nyc_rules.assess_listing(listing, CONFIG)
    assert "broker_fee_fare" not in _codes(a)
    assert a["upfront_cost"]["legitimate_broker_fee"] == 3000


def test_deposit_over_one_month_is_red():
    listing = Listing(rent=3000, security_deposit=6000)
    a = nyc_rules.assess_listing(listing, CONFIG)
    assert "deposit_over_cap" in _codes(a)


def test_application_fee_over_cap_warns():
    listing = Listing(rent=3000, application_fee=75)
    a = nyc_rules.assess_listing(listing, CONFIG)
    assert "application_fee_high" in _codes(a)


def test_income_qualification_unlikely_without_guarantor():
    # 40x of $3800 = $152,000 > $120,000 income, no guarantor -> unlikely.
    listing = Listing(rent=3800)
    result = nyc_rules.income_qualification(listing, CONFIG)
    assert result["status"] == "unlikely"
    assert result["required_income_40x"] == 152000


def test_income_qualification_ok_when_income_high():
    listing = Listing(rent=2500)  # 40x = 100k < 120k income
    assert nyc_rules.income_qualification(listing, CONFIG)["status"] == "ok"


def test_high_walkup_rule():
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup", floor=5), CONFIG) is True
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="walkup", floor=2), CONFIG) is False
    assert nyc_rules.is_high_walkup(Listing(walkup_or_elevator="elevator", floor=9), CONFIG) is False


def test_disguised_fee_detection():
    listing = Listing(rent=3000, notes="Includes a $500 administrative fee at signing.")
    a = nyc_rules.assess_listing(listing, CONFIG)
    assert "disguised_fee" in _codes(a)


def test_upfront_cost_excludes_unhired_broker_fee():
    listing = Listing(rent=3000, security_deposit=3000, application_fee=20,
                      tenant_broker_fee=3000, tenant_hired_broker=False)
    up = nyc_rules.upfront_cost(listing)
    assert up["total"] == 6020  # first month + deposit + app fee, NO broker fee
