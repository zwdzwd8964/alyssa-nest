"""G15.3 review fixes — security and honesty hardening found by the adversarial review.

Guarantees:
- Google routing has a hard daily budget: an anonymous loop over the PUBLIC map routes (move the
  anchor, reload the map data) can never make more metered Google calls than the cap; a refused
  call is never sent or logged as sent, the fallback is labelled, and the map says why.
- A maker-tool POST sent by another site is refused (403) even with access control OFF, so a
  cross-site form can never make an open local instance send NEST_HUB_TOKEN to a hub URL it names
  (nor spend money or write keys); a redirect to another host never carries the hub token along.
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


# ---------------------------------------------------------------------------
# Cross-site POSTs to the maker tools, and the hub token on redirects
# ---------------------------------------------------------------------------
CROSS_SITE = (
    {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
    {"Sec-Fetch-Site": "same-site"},
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
)


def test_a_cross_site_sync_never_sends_the_hub_token(client, monkeypatch):
    import nest.sources._http as http

    seen = []
    monkeypatch.setattr(http, "get_json", lambda url, headers=None, timeout=12:
                        seen.append((url, headers)) or {"listings": []})
    monkeypatch.setenv("NEST_HUB_TOKEN", "HUB-MASTER-token")
    before = Repository().get_settings().get("sync_hub_url")
    for hdrs in CROSS_SITE:                              # access control is OFF here
        r = client.post("/develop/sync", data={"hub_url": "https://evil.example"}, headers=hdrs,
                        follow_redirects=False)
        assert r.status_code == 403, hdrs
    assert seen == []                                    # nothing left the machine
    assert Repository().get_settings().get("sync_hub_url") == before   # nor was the URL stored
    # the maker's own Sync button (same-origin, or a script with no browser headers) still works
    for hdrs in ({"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://testserver"}, {}):
        r = client.post("/develop/sync", data={"hub_url": "https://hub.example"}, headers=hdrs,
                        follow_redirects=False)
        assert r.status_code == 303, hdrs
    assert len(seen) == 3 and all(h == {"X-Nest-Token": "HUB-MASTER-token"} for _u, h in seen)


def test_cross_site_posts_to_every_maker_tool_are_refused(client):
    for path in ("/search/keys", "/develop/vision/mine", "/develop/enrich", "/capture/endpoint",
                 "/duplicates/merge", "/dev/load-samples"):
        r = client.post(path, data={}, headers={"Sec-Fetch-Site": "cross-site"}, follow_redirects=False)
        assert r.status_code == 403, path
    # Alyssa's own open forms and the cross-site capture ingest are not affected
    assert client.post("/map/mode", data={"mode": "walking"}, headers={"Sec-Fetch-Site": "cross-site"},
                       follow_redirects=False).status_code == 303
    r = client.post("/capture", json={"url": "https://example.com/x", "html": "<html>x</html>"},
                    headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://streeteasy.com"})
    assert r.status_code == 400                          # the shape guard, not a CSRF refusal


def test_a_redirect_to_another_host_drops_the_token_header():
    import urllib.request

    from nest.sources import _http

    h = _http._SameHostRedirect()
    req = urllib.request.Request("https://hub.example/export?since=0", headers={"X-Nest-Token": "t"})
    other = h.redirect_request(req, None, 302, "Found", {}, "https://evil.example/export")
    assert other is not None and "X-nest-token" not in other.headers and not other.headers
    downgrade = h.redirect_request(req, None, 302, "Found", {}, "http://hub.example/export")
    assert not downgrade.headers
    same = h.redirect_request(req, None, 302, "Found", {}, "https://hub.example/export?since=1")
    assert same.headers.get("X-nest-token") == "t"


def test_get_json_does_not_carry_the_token_across_a_real_redirect():
    import http.server
    import threading

    from nest.sources import _http

    seen = []

    class Final(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(("final", self.headers.get("X-Nest-Token")))
            body = b'{"listings": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    final = http.server.HTTPServer(("127.0.0.1", 0), Final)

    class Hub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(("hub", self.headers.get("X-Nest-Token")))
            self.send_response(302)
            # "localhost" is another host than "127.0.0.1" to the redirect rule
            self.send_header("Location", f"http://localhost:{final.server_port}/export")
            self.end_headers()

        def log_message(self, *a):
            pass

    hub = http.server.HTTPServer(("127.0.0.1", 0), Hub)
    threads = [threading.Thread(target=s.handle_request, daemon=True) for s in (hub, final)]
    for t in threads:
        t.start()
    try:
        out = _http.get_json(f"http://127.0.0.1:{hub.server_port}/export", headers={"X-Nest-Token": "t"},
                             timeout=5)
    finally:
        hub.server_close()
        final.server_close()
    assert out == {"listings": []}
    assert seen == [("hub", "t"), ("final", None)]


# ---------------------------------------------------------------------------
# The map popup's source link is attribute-safe
# ---------------------------------------------------------------------------
def _js_function(src, name):
    """The full text of ``function name(...){...}`` in ``src`` (brace-matched)."""
    start = src.index("function " + name + "(")
    depth, i = 0, src.index("{", start)
    while True:
        c = src[i]
        depth += c == "{"
        depth -= c == "}"
        if depth == 0:
            return src[start:i + 1]
        i += 1


def test_the_map_popup_never_lets_a_listing_url_break_out_of_its_href(client, tmp_path):
    import json
    import re
    import shutil
    import subprocess

    r = Repository()
    evil = 'https://streeteasy.com/building/x/1" onmouseover="alert(1)'
    _add(r, "1 Quote St", url=evil, attributes={"lat": 40.7, "lng": -73.9})
    page = client.get("/map?status=all").text
    assert "esc(p.url)" not in page                        # the old, quote-unsafe sink is gone
    assert "attr(p.url)" in page and "/^https?:" in page
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available to run the popup builder")
    script = max(re.findall(r"<script>(.*?)</script>", page, re.S), key=len)
    fns = "\n".join(_js_function(script, n) for n in ("esc", "attr", "money", "photoHTML", "popupHTML"))
    pins = [{"id": 1, "title": "t", "url": evil, "photos": []},
            {"id": 2, "title": "t", "url": "javascript:alert(1)", "photos": []},
            {"id": 3, "title": "t", "url": "https://streeteasy.com/building/ok/2", "photos": []}]
    prog = tmp_path / "popup.js"
    prog.write_text(
        "var document={createElement:function(){var t='';return {set textContent(v){t=v;},"
        "get innerHTML(){return t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}};}};\n"
        "var KEY='', anchor=null;\n" + fns + "\n"
        "console.log(JSON.stringify(" + json.dumps(pins) + ".map(popupHTML)));\n", encoding="utf-8")
    out = subprocess.run([node, str(prog)], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    evil_html, js_html, ok_html = json.loads(out.stdout)
    assert 'onmouseover="' not in evil_html and "&quot; onmouseover=&quot;" in evil_html
    assert "javascript:" not in js_html and "source" not in js_html      # only http(s) is linked
    assert 'href="https://streeteasy.com/building/ok/2"' in ok_html
