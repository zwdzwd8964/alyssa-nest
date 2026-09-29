"""G15.3 review fixes — security and honesty hardening found by the adversarial review.

Guarantees:
- Google routing has a hard daily budget: an anonymous loop over the PUBLIC map routes (move the
  anchor, reload the map data) can never make more metered Google calls than the cap; a refused
  call is never sent or logged as sent, the fallback is labelled, and the map says why.
"""
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository

TOKEN = "hardening-Token_456"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("NEST_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("NEST_HUB_TOKEN", raising=False)
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web import app as appmod
    from nest.web import auth

    auth.LOGIN_LIMIT.clear()
    auth.TOKEN_FAIL_LIMIT.clear()
    appmod._rate_hits.clear()
    with TestClient(appmod.app) as c:
        yield c
    auth.LOGIN_LIMIT.clear()
    auth.TOKEN_FAIL_LIMIT.clear()


@pytest.fixture
def locked(client, monkeypatch):
    monkeypatch.setenv("NEST_ACCESS_TOKEN", TOKEN)
    return client


def _add(repo, address, rent=2500, **kw):
    l = Listing(address=address, rent=rent, **kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


# ---------------------------------------------------------------------------
# The daily Google routing budget
# ---------------------------------------------------------------------------
def _fake_matrix(calls):
    def fake(url, headers=None, timeout=12):
        calls.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        if "destinations" not in q:                                   # a geocode
            return {"results": [{"geometry": {"location": {"lat": 40.7, "lng": -73.9}}}]}
        n = len(q["destinations"][0].split("|"))
        return {"rows": [{"elements": [{"status": "OK", "duration": {"value": 600}}] * n}]}
    return fake


def test_an_anonymous_anchor_loop_cannot_exceed_the_daily_google_budget(locked, monkeypatch):
    from nest.sources import _http, routing

    monkeypatch.setenv(routing.DAILY_CAP_ENV, "3")
    r = Repository()
    r.set_setting("secret_gmaps_routing_key", "k")
    r.set_setting("map_online_enabled", True)
    ids = [_add(r, f"{i} Budget St", attributes={"lat": 40.70 + i * 0.001, "lng": -73.95})
           for i in range(30)]                                      # two matrix chunks per cold view
    calls = []
    monkeypatch.setattr(_http, "get_json", _fake_matrix(calls))

    data = None
    for i in range(6):                                              # no cookie, no header
        lat = 40.75 + i * 0.01
        assert locked.post("/map/anchor", data={"lat": str(lat), "lng": "-73.98"},
                           follow_redirects=False).status_code == 303
        data = locked.get("/api/map-data?status=all&mode=driving").json()
    assert len(calls) == 3                                          # never past the cap
    assert "budget" in data["commute_status"] and "used up" in data["commute_status"]
    # the fallback is labelled for what it is, and is not cached as the anchor's answer
    assert {p["commute"]["source"] for p in data["pins"]} <= {"subway_graph", "rough"}
    akey = services._anchor_key((lat, -73.98))
    assert all(Repository().get_commute(i, akey, "driving") is None for i in ids)
    # a refused call is never logged as sent (I3 records what actually left the machine)
    sent = [d for d in Repository().list_decisions(limit=500)
            if d.event_type == "outbound_geo" and d.payload.get("endpoint") != "tiles"]
    assert len(sent) == 3
    # the geocoding path is behind the same budget
    assert locked.post("/map/anchor", data={"address": "1 Budget Plaza"},
                       follow_redirects=False).status_code == 303
    assert len(calls) == 3


def test_the_budget_counts_only_todays_google_calls(repo, monkeypatch):
    from nest.sources import routing

    monkeypatch.setenv(routing.DAILY_CAP_ENV, "2")
    conn = repo._conn()
    conn.execute("INSERT INTO api_usage (provider, step, model, google_calls, estimated_cost, "
                 "pricing_version, status, purpose, created_at) VALUES "
                 "('google','matrix','matrix',50,0,'v','ok','old','2020-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()
    assert routing.google_calls_today(repo) == 0 and not routing.budget_reached(repo)
    from nest.costs import record_usage
    record_usage(repo, provider="google", step="matrix", model="matrix", google_calls=1)
    record_usage(repo, provider="openai", step="vision", model="gpt-5-mini", tokens_in=10)
    assert routing.google_calls_today(repo) == 1 and not routing.budget_reached(repo)
    record_usage(repo, provider="google", step="geocode", model="geocode", google_calls=1)
    assert routing.budget_reached(repo)
    monkeypatch.setenv(routing.DAILY_CAP_ENV, "not-a-number")
    assert routing.daily_call_cap() == routing.DEFAULT_DAILY_CALL_CAP
