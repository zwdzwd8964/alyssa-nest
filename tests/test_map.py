"""G5 — map + commute: honesty on the map (states visible, no fabricated commute,
no vanished listing) and graceful degrade without a Google key."""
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


def _add(repo, **kw):
    listing = Listing(**kw)
    listing.id = repo.add_listing(listing)
    services.score_and_store(repo, listing, log=False)
    return listing.id


def test_map_page_renders_without_key(client):
    r = client.get("/map")
    assert r.status_code == 200
    assert "mapdata" in r.text and "renderSVG" in r.text     # the no-key SVG board path
    assert "verified" in r.text and "unverified" in r.text and "blocked" in r.text   # honesty legend


def test_no_coords_not_plotted_and_no_fabricated_commute(repo):
    v = _add(repo, address="A", rent=3000, is_no_fee=True, attributes={"lat": 40.75, "lng": -73.99})
    u = _add(repo, address="B", rent=3000, attributes={"lat": 40.71, "lng": -74.0})   # is_no_fee None
    nocoord = _add(repo, address="C", rent=3000, is_no_fee=True)                        # no lat/lng
    data = services.map_rows(repo)
    pins = {p["id"]: p for p in data["pins"]}
    assert v in pins and u in pins and nocoord not in pins   # a no-coords listing is NEVER given a fake pin
    assert data["no_coords"] == 1                            # ...it is surfaced in the tray instead
    assert pins[u]["honesty_state"] == "unverified" and pins[v]["honesty_state"] == "verified"
    # No anchor set -> commute is "—", never an invented number.
    assert pins[v]["commute"]["minutes"] is None and pins[v]["commute"]["label"] == "—"


def test_commute_falls_back_to_labelled_subway_without_key(repo):
    repo.set_setting("commute_anchor_lat", 40.7557)          # Times Sq
    repo.set_setting("commute_anchor_lng", -73.9870)
    lid = _add(repo, address="near 72 St", rent=3000, is_no_fee=True,
               attributes={"lat": 40.7784, "lng": -73.9819})
    c = [p for p in services.map_rows(repo)["pins"] if p["id"] == lid][0]["commute"]
    assert c["minutes"] is not None and c["source"] in ("subway_graph", "rough")
    assert "estimated" in c["label"] or "rough" in c["label"]   # labelled, never a bare number


def test_fold_pin_takes_worst_member_honesty_state(repo):
    _add(repo, address="417 Gregory Ave #2", bedrooms=1, rent=1650, is_no_fee=True,
         attributes={"lat": 40.79, "lng": -74.05})
    _add(repo, address="417 Gregory Ave #2", bedrooms=1, rent=1650,               # unverified member
         attributes={"lat": 40.79, "lng": -74.05})
    folded = [p for p in services.map_rows(repo)["pins"] if p["fold_n"] > 1]
    assert folded and folded[0]["honesty_state"] == "unverified"   # worst state wins on the pin


def test_anchor_pin_drop_is_zero_network(client):
    client.post("/map/anchor", data={"lat": "40.75", "lng": "-73.99"}, follow_redirects=False)
    s = Repository().get_settings()
    assert s.get("commute_anchor_lat") == 40.75 and s.get("commute_anchor_lng") == -73.99
