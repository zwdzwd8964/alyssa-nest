"""G13 — Top Picks recommendation surface + honest score recalibration (weak shrinkage).

Load-bearing honesty: shrinkage makes the fit truthful (thin+satisfied ~80 not a fake 100;
a thin miss ~30; nothing-known = the ~60 prior; a LITERAL 100 is unreachable), monotonic in
earned, and blocked still sinks. The recommendation surface never recommends a blocked /
rejected / unmet-must / over-budget listing; confidence is a HARD stratum the bounded
transparent behavior boost can never cross; every pick shows its downsides + coverage caveat
+ both links; near-ties are diversified; and the highest-visibility teaser drops red-flagged
listings.
"""
import pytest
from starlette.testclient import TestClient

from nest import config, recommend, services
from nest.models import FeedbackEvent, Listing
from nest.repository import Repository
from nest.scoring import get_engine
from nest.scoring.weighted_rule_scorer import shrink_fit, SHRINK_PRIOR
from nest.seed import default_preferences


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)


def _add(repo, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


# --- Track B: shrinkage properties -------------------------------------------
def test_shrinkage_properties_and_no_literal_100():
    assert shrink_fit(1, 1, 1) == 80.0                       # thin + satisfied -> ~80, not 100
    assert shrink_fit(0, 1, 1) == 30.0                       # thin + failed -> ~30
    assert shrink_fit(0, 0, 0) == round(100 * SHRINK_PRIOR, 1)   # nothing known -> the prior (60)
    assert shrink_fit(9, 9, 9) == 96.0                       # well-documented -> high, not 100
    assert shrink_fit(5, 5, 1) == 80.0                       # weight-invariant (m in dim units)
    # monotonic in earned at fixed coverage; a literal 100 is impossible for any finite evidence
    for k in (1, 3, 9, 50):
        assert shrink_fit(k, k, k) < 100.0
    assert shrink_fit(3, 9, 9) < shrink_fit(6, 9, 9) < shrink_fit(9, 9, 9)


def test_well_documented_scores_high_never_100_and_blocked_sinks(repo):
    _seed(repo)
    good = Listing(address="G", rent=2000, tenant_broker_fee=0, laundry="in_unit",
                   walkup_or_elevator="elevator", attributes={"subway_walk_min": 5})
    res = get_engine("weighted_rule_v0").score(good, repo.list_preferences(active_only=True), repo.get_settings())
    assert 80 <= res.total < 100.0
    # a deal-breaker-blocked listing still blocked + ranked last regardless of any fit number
    g = _add(repo, address="ok", rent=2000, tenant_broker_fee=0)
    b = _add(repo, address="db", rent=2000, tenant_broker_fee=0, floor=6,
             walkup_or_elevator="walkup", attributes={"has_bedroom_window": True})
    ids = [l.id for l, s in services.ranked(repo)]
    assert ids[-1] == b


# --- Track A: the honest recommendation gate ---------------------------------
def test_top_picks_excludes_blocked_rejected_unmet_and_over_budget(repo):
    _seed(repo)
    ok = _add(repo, address="ok", rent=2000, tenant_broker_fee=0)                      # eligible
    blocked = _add(repo, address="blk", rent=2000, tenant_broker_fee=0, floor=6,
                   walkup_or_elevator="walkup", attributes={"has_bedroom_window": True})
    rej = _add(repo, address="rej", rent=2000, tenant_broker_fee=0)
    lr = repo.get_listing(rej); lr.status = "rejected"; repo.update_listing(lr)
    over = _add(repo, address="over", rent=99999, tenant_broker_fee=0)                 # over budget -> < floor
    ids = {p["listing"].id for p in recommend.top_picks(repo, 12)["picks"]}
    assert ok in ids
    assert blocked not in ids and rej not in ids and over not in ids


def test_confidence_is_a_hard_stratum_the_boost_cannot_cross(repo):
    _seed(repo)
    # a CONFIDENT listing (>=5 known factors, mid fit ~77) must still rank above a THIN listing
    # the behavior boost lifted higher — we trust what we KNOW over a barely-known lucky guess.
    confident = _add(repo, address="conf", rent=2000, tenant_broker_fee=0, laundry="in_unit",
                     walkup_or_elevator="walkup", floor=2,
                     attributes={"subway_walk_min": 5, "has_bedroom_window": True})
    thin = _add(repo, address="thin", rent=2000, tenant_broker_fee=0)
    lt = repo.get_listing(thin); lt.status = "saved"; repo.update_listing(lt)           # boosted
    services.score_and_store(repo, repo.get_listing(thin), log=False)
    picks = recommend.top_picks(repo, 12)["picks"]
    order = [p["listing"].id for p in picks]
    conf_pick = next(p for p in picks if p["listing"].id == confident)
    assert conf_pick["confidence"] == "confident"
    assert order.index(confident) < order.index(thin)        # confident leads the boosted thin


def test_behavior_boost_is_bounded_and_transparent(repo):
    _seed(repo)
    liked = _add(repo, address="L", rent=2000, tenant_broker_fee=0)
    ll = repo.get_listing(liked); ll.status = "liked"; repo.update_listing(ll)
    p = next(p for p in recommend.top_picks(repo, 12)["picks"] if p["listing"].id == liked)
    assert 0 < p["boost"] <= recommend.B_MAX                 # bounded
    assert any("liked" in r for r in p["boost_reasons"])     # transparent (shown reason)


def test_every_pick_carries_reasons_caveat_and_links(repo):
    _seed(repo)
    _add(repo, address="123 Test St", rent=2000, tenant_broker_fee=0, url="https://streeteasy.com/x/1")
    p = recommend.top_picks(repo, 12)["picks"][0]
    assert p["why_reasons"]                                  # a grounded reason
    assert p["caveat"] and "factors" in p["caveat"]          # the coverage caveat (thin data)
    assert p["url"]                                          # the external link is carried


def test_diversify_spreads_neighborhoods_within_ties(repo):
    _seed(repo)
    for i, hood in enumerate(["A", "A", "A", "A", "B", "C", "D"]):
        _add(repo, address=f"{i} St", rent=2000, tenant_broker_fee=0, neighborhood=hood)
    picks = recommend.top_picks(repo, 4)["picks"]
    hoods = [p["listing"].neighborhood for p in picks]
    assert len(set(hoods)) >= 3                              # not 4 near-identical "A" listings


def test_honest_empty_when_nothing_qualifies(repo):
    _seed(repo)
    _add(repo, address="over", rent=99999, tenant_broker_fee=0)   # over budget -> excluded
    data = recommend.top_picks(repo, 12)
    assert data["picks"] == [] and data["excluded"]["below_floor"] >= 1   # G15.3: key renamed


# --- the surfaces render ------------------------------------------------------
def test_top_picks_page_and_welcome_teaser_render(client):
    tp = client.get("/top-picks")
    assert tp.status_code == 200 and "Top Picks" in tp.text and "picks of" in tp.text
    assert client.get("/top-picks?sort=fit").status_code == 200
    # the welcome page renders gracefully whether or not any listing qualifies for the teaser
    w = client.get("/welcome")
    assert w.status_code == 200 and "Hi, Alyssa" in w.text
