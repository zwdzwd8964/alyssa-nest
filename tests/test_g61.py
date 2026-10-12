"""G6.1 — transit commute mode · marker honesty · cross-device capture + Railway-hub sync.

Guarantees: commute mode is user-selectable + defaults to transit + caches per-mode +
labels honestly (a fallback never claims to be the requested mode); marker size=fit never
lets blocked/unverified be the celebrated 'best'; the open /capture endpoint is guarded
(shape + rate limit); /export is cursor-correct; a local pull is idempotent, logged, and
never deletes.
"""
import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def _add(repo, addr, rent, **kw):
    l = Listing(address=addr, rent=rent, **kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


# --- T1 transit mode --------------------------------------------------------
def test_commute_label_reflects_requested_mode_but_fallback_stays_honest():
    google = services._commute_label(20, "google", "", None, "driving")
    assert "Google · driving" in google["label"] and google["mode"] == "driving"
    # the offline estimate is a subway heuristic — it must NOT claim to be "driving"
    fb = services._commute_label(20, "subway_graph", "", None, "driving")
    assert "estimated · subway" in fb["label"]


def test_commute_status_states_why_it_fell_back(repo):
    s = repo.get_settings()
    assert "anchor" in services.commute_status(s, "transit").lower()   # no anchor set yet
    repo.set_setting("commute_anchor_lat", 40.75)
    repo.set_setting("commute_anchor_lng", -73.99)
    msg = services.commute_status(repo.get_settings(), "transit")
    assert "offline subway estimate" in msg          # honest: not the live Google number...
    assert "online routing is off" in msg or "no routing key" in msg   # ...and exactly why


def test_mode_persists_and_map_rows_threads_it(client):
    client.post("/map/mode", data={"mode": "walking"}, follow_redirects=False)
    assert Repository().get_settings().get("commute_mode") == "walking"
    assert services.map_rows(Repository(), mode="driving")["mode"] == "driving"
    assert services.map_rows(Repository(), mode="nonsense")["mode"] == "transit"   # guarded default


def test_commute_cache_is_per_mode(repo):
    lid = _add(repo, "C", 3000, attributes={"lat": 40.7, "lng": -74.0})
    repo.set_commute(lid, "ak", "transit", 10, "google", "s")
    repo.set_commute(lid, "ak", "walking", 41, "google", "s")
    assert repo.get_commute(lid, "ak", "transit")["minutes"] == 10
    assert repo.get_commute(lid, "ak", "walking")["minutes"] == 41   # no cross-mode bleed


# --- T2 marker honesty ------------------------------------------------------
def test_exactly_one_best_and_never_blocked_or_unverified(repo):
    _add(repo, "V1", 3000, is_no_fee=True, attributes={"lat": 40.71, "lng": -74.0})
    _add(repo, "V2", 2500, is_no_fee=True, attributes={"lat": 40.72, "lng": -74.0})
    _add(repo, "U", 2000, attributes={"lat": 40.73, "lng": -74.0})            # unverified (is_no_fee None)
    pins = services.map_rows(repo)["pins"]
    best = [p for p in pins if p.get("best")]
    assert len(best) == 1 and best[0]["honesty_state"] in ("verified", "none")
    assert not any(p.get("best") and p["honesty_state"] in ("unverified", "blocked") for p in pins)
    # every pin still carries its honesty_state + fit for the size/encoding (nothing dropped)
    assert all("honesty_state" in p and "fit" in p and "status" in p for p in pins)


def test_map_renders_pill_markers_on_both_paths(client, monkeypatch):
    r = r2 = Repository()
    _add(r2, "A", 3200, is_no_fee=True, attributes={"lat": 40.78, "lng": -73.98})
    html = client.get("/map").text
    assert "svgPin" in html and "fitScale" in html                       # SVG price pills
    assert "Commute by" in html and "commutestatus" in html              # T1 selector + honest line
    # G19 (Q7): the Google path is rendered only with a browser key and the online map on
    assert "gpill" not in html
    monkeypatch.setenv("NEST_GMAPS_BROWSER_KEY", "fake-browser-key")      # never a real key
    r.set_setting("map_online_enabled", True)
    html = client.get("/map").text
    assert "gpill" in html and "svgPin" in html and "fitScale" in html   # Google + SVG price pills


# --- T3 capture guards ------------------------------------------------------
def test_capture_rejects_non_streeteasy_but_accepts_real(client):
    bad = client.post("/capture", json={"url": "https://example.com/x", "html": "<html>x</html>", "kind": "search"})
    assert bad.status_code == 400
    empty = client.post("/capture", json={"url": "https://streeteasy.com/x/1", "html": "", "kind": "search"})
    assert empty.status_code == 400                    # streeteasy but no html -> junk
    ok = client.post("/capture", json={"url": "https://streeteasy.com/building/x/2a",
                                       "html": "<html><body>hi</body></html>", "kind": "search"})
    assert ok.status_code == 200 and ok.json()["ok"] is True


def test_rate_limit_guard_trips_after_the_cap():
    from nest.web import app as appmod
    appmod._rate_hits.clear()
    ip = "9.9.9.9"
    for _ in range(appmod._RATE_MAX):
        assert appmod._rate_ok(ip)
    assert appmod._rate_ok(ip) is False                # over the generous cap
    assert appmod._rate_ok("8.8.8.8") is True          # another IP is unaffected


# --- T3 export + idempotent pull-sync --------------------------------------
def test_export_feed_is_cursor_correct(client):
    r = Repository()
    r.add_listing(Listing(address="X1", url="https://streeteasy.com/a", rent=3000))
    b = r.add_listing(Listing(address="X2", url="https://streeteasy.com/b", rent=3100))
    allrows = client.get("/export?since=0").json()
    assert allrows["count"] >= 2 and allrows["max_id"] >= b
    after = client.get(f"/export?since={allrows['max_id']}").json()
    assert after["count"] == 0                          # nothing past the latest cursor


def test_pull_sync_is_idempotent_and_logged(repo, monkeypatch):
    import nest.sources._http as http

    payload = {"listings": [
        {"id": 5, "url": "https://streeteasy.com/x/1", "address": "Hub A", "rent": 3000, "attributes": {}},
        {"id": 6, "url": "https://streeteasy.com/x/2", "address": "Hub B", "rent": 3200, "attributes": {}},
    ], "max_id": 6}
    monkeypatch.setattr(http, "get_json", lambda url: payload)

    first = services.pull_sync(repo, "https://hub.example", 0)
    assert first["added"] == 2 and repo.count_listings() == 2
    assert repo.get_settings().get("last_sync_id") == 6
    # a second pull of the same rows adds nothing (url-dedup) — no duplicates, no deletes
    second = services.pull_sync(repo, "https://hub.example", 6)
    assert second["added"] == 0 and second["skipped"] == 2 and repo.count_listings() == 2
    # both syncs are logged to the append-only memory (I3 floor)
    assert sum(1 for d in repo.list_decisions() if d.event_type == "sync") == 2


def test_sync_failure_is_logged_not_swallowed(client, monkeypatch):
    import nest.sources._http as http

    def boom(url):
        raise RuntimeError("network down")
    monkeypatch.setattr(http, "get_json", boom)
    client.post("/develop/sync", data={"hub_url": "https://hub.example"}, follow_redirects=False)
    decisions = Repository().list_decisions()
    assert any(d.event_type == "sync" and "failed" in d.summary for d in decisions)
