"""G19 S2 — the listing page's map, "Where it is" (§3.2, Q5–Q8), and the /map tile fix (Q7).

Load-bearing: the position is /map's own rule (the listing's lat/lng, never invented); Google's
tiles load only with coordinates, a browser key and the online map on; rendering a page logs
nothing — the page's beacon logs ONE ``outbound_geo`` tile session just before it injects the Maps
script, and the beacon is refused (nothing logged) whenever the map may not load or another site
sent it. /map now loads tiles only when the key is set AND the online map is on, and logs every
such load, with or without a commute anchor. The browser key here is a fake string: no test ever
reaches Google.
"""
import re

import pytest
from starlette.testclient import TestClient

from nest import db, services
from nest.models import Listing

HTML = {"accept": "text/html"}
FAKE_KEY = "fake-browser-key-g19"          # never a real key; nothing here contacts Google
KEY_ENV = "NEST_GMAPS_BROWSER_KEY"
LOADER = "maps.googleapis.com/maps/api/js"
COORDS = {"lat": 40.7784, "lng": -73.9819}


# --------------------------------------------------------------------------- #
#  Helpers                                                                     #
# --------------------------------------------------------------------------- #
def _add(repo, **kw):
    kw.setdefault("source", "streeteasy")
    kw.setdefault("rent", 2500.0)
    kw.setdefault("address", "123 W 72nd St #4B")
    kw.setdefault("neighborhood", "Upper West Side")
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, repo.get_listing(l.id), log=False)
    return l.id


def _client():
    from nest.web.app import app
    return TestClient(app)


def _get(path):
    with _client() as c:
        r = c.get(path, headers=HTML)
    assert r.status_code == 200, path
    return r.text


def _tile_logs(repo):
    return [d for d in repo.list_decisions(limit=500) if d.event_type == "outbound_geo"]


def _scores_snapshot():
    conn = db.connect()
    try:
        return tuple(conn.execute("SELECT COUNT(*), MAX(id) FROM scores").fetchone())
    finally:
        conn.close()


def _where(page):
    """The "Where it is" section's HTML."""
    i = page.index("<h3>Where it is</h3>")
    return page[page.rindex("<section", 0, i):page.index("</section>", i)]


@pytest.fixture
def online(repo, monkeypatch):
    """A browser key (fake) and the online map switched on."""
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    repo.set_setting("map_online_enabled", True)
    return repo


# --------------------------------------------------------------------------- #
#  The shared rule and detail_map (pure: no network, no log)                   #
# --------------------------------------------------------------------------- #
def test_listing_coord_is_the_map_rule_and_the_old_name_stays():
    assert services._listing_coord is services.listing_coord           # map_rows / commute_for_rows
    assert services.listing_coord(Listing(attributes={"lat": "40.7", "lng": -73.9})) == (40.7, -73.9)
    assert services.listing_coord(Listing(attributes={"lat": 40.7})) is None
    assert services.listing_coord(Listing(attributes={"lat": "x", "lng": 1})) is None
    assert services.listing_coord(Listing(attributes=None)) is None


def test_detail_map_states_and_links():
    here = Listing(address="123 W 72nd St #4B", neighborhood="Upper West Side", attributes=dict(COORDS))
    nowhere = Listing(address="123 W 72nd St #4B", neighborhood="Upper West Side")
    on = {"map_online_enabled": True, "secret_gmaps_browser_key": FAKE_KEY, "map_id": "MID"}

    m = services.detail_map(on, here)
    assert m["state"] == "map" and m["coords"] == [40.7784, -73.9819] and m["key"] == FAKE_KEY
    assert m["map_id"] == "MID" and m["address"] == "123 W 72nd St #4B"
    assert m["gmaps_url"] == "https://www.google.com/maps/search/?api=1&query=40.7784,-73.9819"

    n = services.detail_map(on, nowhere)                                # no position: never invented
    assert n["state"] == "no_coords" and n["coords"] is None and n["key"] == ""
    assert n["gmaps_url"] == ("https://www.google.com/maps/search/?api=1&query="
                              "123+W+72nd+St+%234B%2C+Upper+West+Side")

    k = services.detail_map({"map_online_enabled": True}, here)
    assert k["state"] == "no_key" and k["key"] == "" and k["map_id"] == "DEMO_MAP_ID"
    assert k["gmaps_url"].endswith("query=40.7784,-73.9819")
    off = services.detail_map(dict(on, map_online_enabled=False), here)
    assert off["state"] == "offline" and off["key"] == ""               # the key only for 'map'

    bare = services.detail_map(on, Listing(neighborhood="Upper West Side"))
    assert bare["state"] == "no_coords" and bare["gmaps_url"] is None   # no address: no link at all
    assert set(services.DETAIL_MAP_STATES) == {"map", "no_coords", "no_key", "offline"}


# --------------------------------------------------------------------------- #
#  The listing page                                                            #
# --------------------------------------------------------------------------- #
def test_coords_and_key_render_the_map_block_and_log_nothing(online):
    repo = online
    lid = _add(repo, attributes=dict(COORDS))
    page = _get(f"/listings/{lid}")
    _get(f"/listings/{lid}?view=full")
    sec = _where(page)
    assert 'class="where-map" id="where-map"' in sec and 'id="map"' not in page   # its own box
    assert LOADER + "?key=" in sec and "callback=__nestWhereInit" in sec
    assert "libraries=marker" in sec and "loading=async" in sec
    assert "AdvancedMarkerElement" in sec and sec.count("new g.marker.AdvancedMarkerElement") == 1
    assert "IntersectionObserver" in sec and "gm_authFailure" in sec and "s.onerror = fallback" in sec
    assert f"'/listings/' + D.id + '/map-session'" in sec
    # the page data: a JSON block like map.html's, the key only because the state is 'map'
    data = re.search(r'<script id="where-data" type="application/json">(.*?)</script>', sec, re.S)
    assert data and FAKE_KEY in data.group(1) and "[40.7784, -73.9819]" in data.group(1)
    assert "Open in Google Maps" in sec and "query=40.7784,-73.9819" in sec
    # the beacon goes first, the loader only after an ok answer
    assert sec.index("/map-session") > sec.index("function inject()")
    assert re.search(r"if \(j && j\.ok\) \{ inject\(\); \}", sec)
    assert _tile_logs(repo) == []                                       # rendering logs nothing


def test_the_section_sits_under_the_gallery_in_both_views(online):
    repo = online
    lid = _add(repo, attributes=dict(COORDS, image="http://x/thumb.webp"))
    page = _get(f"/listings/{lid}")
    sec = _where(page)
    head = sec[:sec.index(">") + 1]
    assert "data-full" not in head and "data-simple" not in head        # ★ both views
    assert page.index('class="gallery"') < page.index("<h3>Where it is</h3>") < page.index("What we know")


def test_one_beacon_post_writes_exactly_one_tile_session(online):
    repo = online
    lid = _add(repo, attributes=dict(COORDS))
    with _client() as c:
        before = _scores_snapshot()                                     # after the app's own startup
        r = c.post(f"/listings/{lid}/map-session", headers={"accept": "application/json"})
        after = _scores_snapshot()
    assert r.status_code == 200 and r.json() == {"ok": True, "state": "map"}
    assert after == before                                              # never rescored
    logs = _tile_logs(repo)
    assert len(logs) == 1
    d = logs[0]
    assert d.listing_id == lid
    assert d.payload == {"provider": "google", "endpoint": "tiles", "origin": [40.7784, -73.9819],
                         "destinations_count": 0}
    assert d.summary.startswith("Map session opened") and str(lid) in d.summary


def test_the_beacon_is_refused_when_the_map_may_not_load(repo, monkeypatch):
    no_coords = _add(repo)
    here = _add(repo, attributes=dict(COORDS))
    repo.set_setting("map_online_enabled", True)
    with _client() as c:
        assert c.post(f"/listings/{here}/map-session").status_code == 400       # no key
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        r = c.post(f"/listings/{no_coords}/map-session")                       # no coordinates
        assert r.status_code == 400 and r.json()["state"] == "no_coords"
        repo.set_setting("map_online_enabled", False)
        r = c.post(f"/listings/{here}/map-session")                            # the online map off
        assert r.status_code == 400 and r.json()["state"] == "offline"
        assert c.post("/listings/999999/map-session").status_code == 404
    assert _tile_logs(repo) == []


def test_a_cross_site_or_stale_dataset_beacon_is_refused(online):
    repo = online
    lid = _add(repo, attributes=dict(COORDS))
    with _client() as c:
        assert c.post(f"/listings/{lid}/map-session",
                      headers={"sec-fetch-site": "cross-site"}).status_code == 403
        assert c.post(f"/listings/{lid}/map-session",
                      headers={"origin": "https://evil.example"}).status_code == 403
        r = c.post(f"/listings/{lid}/map-session",
                   headers={"x-nest-dataset": "some-other-dataset", "accept": "application/json"})
        assert r.status_code == 409                                     # the G17 stamp check
    assert _tile_logs(repo) == []


def test_the_beacon_route_is_public_and_dataset_stamped():
    from nest.web import auth
    from nest.web.app import _DATASET_EXEMPT
    key = ("POST", "/listings/{listing_id}/map-session")
    assert auth.ROUTE_POLICY[key] == auth.PUBLIC
    assert auth.classify("POST", "/listings/1/map-session") == auth.PUBLIC
    assert "/listings/{listing_id}/map-session" not in _DATASET_EXEMPT


def test_no_coordinates_shows_the_address_link_and_says_so(online):
    repo = online
    lid = _add(repo)                                                    # a key and the map on, no lat/lng
    page = _get(f"/listings/{lid}")
    sec = _where(page)
    assert "Location not available yet" in sec and "123 W 72nd St #4B" in sec
    assert ('href="https://www.google.com/maps/search/?api=1&amp;query='
            '123+W+72nd+St+%234B%2C+Upper+West+Side"') in sec
    assert LOADER not in page and FAKE_KEY not in page and "where-map" not in page
    assert _tile_logs(repo) == []


def test_no_key_shows_the_link_by_coordinates_and_no_loader(repo):
    repo.set_setting("map_online_enabled", True)
    lid = _add(repo, attributes=dict(COORDS))
    page = _get(f"/listings/{lid}")
    sec = _where(page)
    assert "The online map is off here" in sec and "query=40.7784,-73.9819" in sec
    assert LOADER not in page and "where-map" not in page and "Location not available yet" not in sec


def test_the_online_map_switched_off_shows_the_link_and_no_loader(repo, monkeypatch):
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    repo.set_setting("map_online_enabled", False)
    lid = _add(repo, attributes=dict(COORDS))
    page = _get(f"/listings/{lid}")
    assert "The online map is off here" in _where(page) and "Open in Google Maps" in _where(page)
    assert LOADER not in page and FAKE_KEY not in page and "where-map" not in page
    assert _tile_logs(repo) == []


def test_untrusted_text_is_escaped_in_the_section_and_its_data(online):
    repo = online
    lid = _add(repo, title="</script><script>alert(1)</script>", address="1 <b>Main</b> St",
               attributes=dict(COORDS))
    sec = _where(_get(f"/listings/{lid}"))
    assert "1 &lt;b&gt;Main&lt;/b&gt; St" in sec and "<b>Main</b>" not in sec
    data = re.search(r'<script id="where-data" type="application/json">(.*?)</script>', sec, re.S).group(1)
    assert "<" not in data and "\\u003c/script\\u003e" in data


# --------------------------------------------------------------------------- #
#  /map (Q7): tiles only with the key AND the online map on; every load logged #
# --------------------------------------------------------------------------- #
def test_map_page_with_the_online_map_off_loads_no_tiles_and_logs_nothing(repo, monkeypatch):
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    repo.set_setting("map_online_enabled", False)
    repo.set_setting("commute_anchor_lat", 40.7557)
    repo.set_setting("commute_anchor_lng", -73.9870)
    _add(repo, attributes=dict(COORDS))
    page = _get("/map")
    assert "renderSVG" in page                                          # the offline board
    assert LOADER not in page and "__nestInit" not in page and FAKE_KEY not in page
    assert '"key": ""' in page
    assert _tile_logs(repo) == []


def test_map_page_without_a_key_logs_nothing(repo):
    repo.set_setting("map_online_enabled", True)
    repo.set_setting("commute_anchor_lat", 40.7557)
    repo.set_setting("commute_anchor_lng", -73.9870)
    page = _get("/map")
    assert "renderSVG" in page and LOADER not in page
    assert _tile_logs(repo) == []


def test_map_page_logs_every_tile_load_even_without_an_anchor(online):
    repo = online
    _add(repo, attributes=dict(COORDS))
    page = _get("/map")
    assert LOADER in page and FAKE_KEY in page and "__nestInit" in page
    assert '"center": [40.75, -73.98]' in page                          # where it opens, from the server
    logs = _tile_logs(repo)
    assert len(logs) == 1 and logs[0].listing_id is None
    assert logs[0].payload == {"provider": "google", "endpoint": "tiles",
                               "origin": list(services.MAP_CENTER), "destinations_count": 0}
    assert "no commute anchor" in logs[0].summary

    repo.set_setting("commute_anchor_lat", 40.7557)
    repo.set_setting("commute_anchor_lng", -73.9870)
    _get("/map")
    logs = _tile_logs(repo)
    assert len(logs) == 2 and logs[0].payload["origin"] == [40.7557, -73.987]   # newest first
    assert "near the commute anchor" in logs[0].summary


def test_log_tile_session_is_the_one_writer(repo):
    did = services.log_tile_session(repo, (40.7, -73.9), listing_id=None, where="somewhere")
    d = _tile_logs(repo)[0]
    assert d.id == did and d.summary == "Map session opened — online Google tiles active, viewport somewhere."
    assert d.payload["endpoint"] == "tiles" and d.payload["origin"] == [40.7, -73.9]
