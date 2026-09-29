"""G11 — welcome/splash page + honest fit-score calibration.

Load-bearing honesty (Track B is constitutionally sensitive): the fit RISES only by
removing an unfair missing-data penalty (unknown dimensions leave the denominator), NEVER
by flattering — a genuinely poor fit (known misses) stays low, a deal-breaker-blocked
listing still reads blocked and sinks last regardless of its number, the coverage
(known/active) is always exposed, and thin evidence is presented muted/thin, not as false
confidence. Track A makes no listing claims (nothing to overstate) and adds no auth.
"""
import pytest
from starlette.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository
from nest.scoring import get_engine
from nest.scoring.weighted_rule_scorer import (
    MIN_COVERAGE, MIN_CONFIDENT, confidence_tier, fit_band)
from nest.seed import default_preferences


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def _prefs(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)         # so within_budget is evaluable (a KNOWN dim)
    return repo.list_preferences(active_only=True)


def _score(repo, listing, engine="weighted_rule_v0"):
    return get_engine(engine).score(listing, repo.list_preferences(active_only=True), repo.get_settings())


# --- the pure confidence/band helpers ---------------------------------------
def test_confidence_tiers_and_bands():
    assert confidence_tier(0) == "muted"
    assert confidence_tier(1) == "thin" and confidence_tier(MIN_CONFIDENT - 1) == "thin"
    assert confidence_tier(MIN_CONFIDENT) == "confident"
    assert fit_band(90) == "Strong match" and fit_band(20) == "Weak match"
    assert fit_band(90, low_coverage=True) == "Limited info"   # nothing known -> never a confident band


# --- the core fix: unknowns leave the denominator ---------------------------
def test_unknown_dimensions_do_not_dilute_the_fit(repo):
    _prefs(repo)
    # satisfies its known musts (no broker fee + within budget), the rest unknown
    known_good = Listing(address="A", rent=2000, tenant_broker_fee=0)
    res = _score(repo, known_good)
    m = res.metrics
    # of what we KNOW it fits well -> a HIGH fit (G13 shrinkage: ~80-90, never a literal 100),
    # NOT dragged toward 0 by the unknown dims
    assert 80 <= res.total < 100.0
    assert m["known_dims"] < m["active_dims"]                 # most dims are unknown
    assert m["coverage"] == round(m["known_dims"] / m["active_dims"], 3)
    assert 0 < m["known_possible"] < m["possible"]           # masked denominator < full denominator


def test_a_known_miss_still_lowers_the_fit(repo):
    _prefs(repo)
    # differ only in ONE known dimension: the broker fee flips from satisfied to a miss
    ok = Listing(address="A", rent=2000, tenant_broker_fee=0, laundry="in_unit")
    miss = Listing(address="B", rent=2000, tenant_broker_fee=3000, laundry="in_unit")
    assert _score(repo, miss).total < _score(repo, ok).total   # a real miss counts (no flattering)


def test_no_dishonest_inflation_poor_fit_stays_low(repo):
    _prefs(repo)
    # every KNOWN dimension is a miss -> the fit must stay low + land in a weak band
    poor = Listing(address="P", rent=999999, tenant_broker_fee=5000, laundry="none")
    res = _score(repo, poor)
    assert res.total < 45
    assert fit_band(res.total, res.metrics["low_coverage"]) in ("Weak match", "Fair match", "Limited info")


# --- blocked sinks regardless of the number (I2) -----------------------------
def test_blocked_listing_still_blocked_and_ranks_last(repo):
    _prefs(repo)
    good = Listing(address="G", rent=2000, is_no_fee=True); good.id = repo.add_listing(good)
    # a deal-breaker: a 5th-floor+ walk-up (the seeded high_walkup deal-breaker)
    blocked = Listing(address="D", rent=2000, is_no_fee=True, floor=6,
                      walkup_or_elevator="walkup", attributes={"has_bedroom_window": True})
    blocked.id = repo.add_listing(blocked)
    for l in (good, blocked):
        services.score_and_store(repo, l, log=False)
    assert _score(repo, blocked).blocked is True
    ranked = services.ranked(repo)                             # blocked sinks to the bottom
    ids = [l.id for l, s in ranked]
    assert ids[-1] == blocked.id and ids.index(good.id) < ids.index(blocked.id)


def test_coverage_metric_is_exposed_and_low_coverage_flag(repo):
    _prefs(repo)
    res = _score(repo, Listing(address="A", rent=2000, is_no_fee=True))
    for k in ("coverage", "known_dims", "active_dims", "known_possible", "low_coverage",
              "confidence", "band", "min_coverage"):
        assert k in res.metrics
    assert res.metrics["min_coverage"] == MIN_COVERAGE


def test_lean_minimal_composes_the_masked_denominator(repo):
    _prefs(repo)
    l = Listing(address="A", rent=2000, is_no_fee=True, attributes={"has_bedroom_window": True})
    lean = _score(repo, l, "lean_minimal_v1")
    base = _score(repo, l, "weighted_rule_v0")
    # with no soft features the lean engine degrades to the (masked) baseline fit
    assert lean.total == base.total
    assert "confidence" in lean.metrics and "coverage" in lean.metrics


# --- re-score is logged ------------------------------------------------------
def test_rescore_all_repopulates_and_logs(repo):
    _prefs(repo)
    l = Listing(address="A", rent=2000, is_no_fee=True); l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    services.rescore_all(repo, reason="g11 calibration")
    assert any(d.event_type == "score" and "g11" in d.summary.lower() for d in repo.list_decisions())


# --- Track A: the welcome page ----------------------------------------------
def test_welcome_renders_greeting_enter_and_no_auth(client):
    r = client.get("/welcome")
    assert r.status_code == 200                               # open, no auth
    assert "Hi, Alyssa" in r.text and "Enter Nest" in r.text
    assert 'href="/"' in r.text                               # Enter -> the app
    # renders whatever comics the folder holds (or a plain greeting if none) — and any comic
    # <img> carries an onerror handler, so a missing asset is never a broken image.
    assert ('id="stage"' not in r.text) or ('onerror=' in r.text)


def test_home_shell_has_first_visit_redirect_and_footer_link(client):
    r = client.get("/")
    assert r.status_code == 200                               # server still serves the app (client-side redirect)
    assert "nest_welcomed" in r.text                          # the remembered-dismissal redirect script
    assert 'href="/welcome"' in r.text                        # re-viewable from the footer
