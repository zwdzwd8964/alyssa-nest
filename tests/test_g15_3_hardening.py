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


def test_the_daily_google_budget_defaults_to_1000_and_the_env_overrides_it(monkeypatch):
    # The Human's choice (2026-09-30). Only located listings are routed (~390 in production),
    # so one fresh anchor is ~16 matrix calls per travel mode, ~48 across all three.
    from nest.sources import routing

    monkeypatch.delenv(routing.DAILY_CAP_ENV, raising=False)
    assert routing.DEFAULT_DAILY_CALL_CAP == 1000
    assert routing.daily_call_cap() == 1000
    monkeypatch.setenv(routing.DAILY_CAP_ENV, "  ")
    assert routing.daily_call_cap() == 1000
    monkeypatch.setenv(routing.DAILY_CAP_ENV, "250")
    assert routing.daily_call_cap() == 250
    monkeypatch.setenv(routing.DAILY_CAP_ENV, "-5")
    assert routing.daily_call_cap() == 0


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
    # the map page's own script (G19: without a key its Google path is not rendered, so it is
    # no longer the page's longest script)
    script = next(s for s in re.findall(r"<script>(.*?)</script>", page, re.S) if "function popupHTML(" in s)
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


# ---------------------------------------------------------------------------
# Every required move-in line is counted (not just deposit / application / broker)
# ---------------------------------------------------------------------------
def _fee(label, amount, calc="FLAT_FEE", requirement="REQUIRED", refundable=False):
    return {"typeLabel": label, "requirement": requirement,
            "refundability": {"type": "REFUNDABLE" if refundable else "NON_REFUNDABLE"},
            "calculation": {"calculationType": calc, "feeQuantifier": amount}}


def test_parse_pricing_keeps_the_other_required_move_in_lines():
    from nest.sources.se_detail import parse_pricing

    out = parse_pricing({"price": 1800, "moveInFees": [
        _fee("Application fee", 200), _fee("Security deposit", 1800, refundable=True),
        _fee("Move-in deposit", 450, refundable=True), _fee("Move-in fee", 50),
        _fee("Credit check", 20, calc="PER_ITEM_FIXED"), _fee("Pet fee", 300, requirement="OPTIONAL")]})
    assert out["application_fee"] == 200 and out["security_deposit"] == 1800
    assert out["other_move_in_fees"] == [
        {"label": "Move-in deposit", "amount": 450.0, "refundable": True},
        {"label": "Move-in fee", "amount": 50.0, "refundable": False},
        {"label": "Credit check", "amount": None, "refundable": False},   # per applicant: not a flat figure
    ]                                                                    # an OPTIONAL line is not a charge
    plain = parse_pricing({"price": 2000, "moveInFees": [_fee("Application fee", 20)]})
    assert plain["other_move_in_fees"] is None


def test_other_listed_fees_count_and_an_unpriced_one_keeps_the_total_partial():
    from nest.domain.nyc_rules import total_cost_over_lease, upfront_cost

    base = dict(rent=1800, security_deposit=1800, application_fee=200, tenant_broker_fee=0.0, is_no_fee=True)
    known = Listing(**base, attributes={"other_move_in_fees": [
        {"label": "Move-in deposit", "amount": 450, "refundable": True},
        {"label": "Move-in fee", "amount": 50, "refundable": False}]})
    u = upfront_cost(known)
    assert u["total"] == 1800 + 1800 + 200 + 450 + 50 and u["complete"] is True
    assert u["other_listed_fees"] == 500 and u["other_listed_fee_labels"] == ["Move-in deposit", "Move-in fee"]
    assert total_cost_over_lease(known)["nonrefundable_fees"] == 200 + 50      # the refundable deposit is not
    unpriced = Listing(**base, attributes={"other_move_in_fees": [
        {"label": "Move-in fee", "amount": 50, "refundable": False},
        {"label": "Credit check", "amount": None, "refundable": False}]})
    u = upfront_cost(unpriced)
    assert u["total"] == 1800 + 1800 + 200 + 50
    assert u["complete"] is False and u["unknown_components"] == ["other_listed_fees"]
    assert upfront_cost(Listing(**base))["complete"] is True                     # nothing else listed


def test_a_no_fee_card_never_understates_a_listed_fee_schedule(client):
    """Listing 420 of the real corpus lists a $450 move-in deposit, a $50 move-in fee and a $20
    credit check besides rent, deposit and application fee. Once a NO FEE search card says the
    broker fee is 0 the total is complete, so it must count those lines: $4,320, not $3,800
    (at $3,800 it used to beat a real $4,010 total for "lowest move-in")."""
    import glob
    import json

    from nest.web.app import _compare_view, _upfront_view

    caps = [json.load(open(p, encoding="utf-8"))
            for p in sorted(glob.glob("data_test/captures/raw-00412-*.json"))]
    if not caps:
        pytest.skip("the real 2104 Holland Ave capture is not on disk")
    r = Repository()
    cap = caps[0]
    services.ingest_capture(r, cap["url"], cap["title"], cap["kind"], cap["html"])
    lid = next(l.id for l in r.list_listings() if "2104-holland-avenue-bronx/1d" in (l.url or ""))
    fees = r.get_listing(lid).attributes.get("other_move_in_fees")
    assert [(f["label"], f["amount"]) for f in fees] == [
        ("Move-in deposit", 450.0), ("Move-in fee", 50.0), ("Credit check", 20.0)]
    merged, _changed = services._merge_enrich(r.get_listing(lid), {"is_no_fee": True, "tenant_broker_fee": 0.0})
    r.update_listing(merged)
    services.score_and_store(r, merged, log=False)
    view = _upfront_view(r.get_listing(lid), r.latest_score(lid))
    assert view["complete"] is True and view["total"] == 4320
    rival = _add(r, "Complete Rival", rent=2000, security_deposit=1990, application_fee=20,
                 tenant_broker_fee=0.0)                                   # $4,010
    rows = [{"listing": r.get_listing(i), "score": r.latest_score(i), "commute": {}} for i in (lid, rival)]
    move = next(d for d in _compare_view(rows)["dims"] if d["label"] == "Move-in cost")
    assert [c["win"] for c in move["cells"]] == [False, True]
    page = client.get(f"/listings/{lid}").text
    assert "Other listed fees" in page and "$520" in page


# ---------------------------------------------------------------------------
# A StreetEasy search page never becomes a "place"
# ---------------------------------------------------------------------------
WIDE_MAP = ('<!DOCTYPE html>\n<!-- saved from url=(0056)https://streeteasy.com/for-rent/hoboken/'
            'price:1000-2000 -->\n<html><head><title>Hoboken rentals</title></head><body>'
            '<div data-testid="srp_wide_map"></div><h1>7 Laidlaw Avenue</h1></body></html>')


def test_is_search_url():
    from nest.sources.se_parser import is_search_url

    for u in ("https://streeteasy.com/for-rent/hoboken/price:1000-2000", "https://www.streeteasy.com/for-rent",
              "/for-sale/nyc?page=2", "https://streeteasy.com/FOR-RENT/nyc"):
        assert is_search_url(u), u
    for u in ("https://streeteasy.com/building/x/1", "https://streeteasy.com/rental/4712345",
              "https://streeteasy.com/for-rentals/x", "", None):
        assert not is_search_url(u), u


def test_a_card_less_search_page_adds_no_listing(client):
    import glob
    import json

    from nest.sources import se_parser

    assert se_parser.parse_page(WIDE_MAP, "https://streeteasy.com/for-rent/hoboken/price:1000-2000", "auto") == []
    # the Save-As import (url '' + kind 'auto'), the bookmarklet (kind 'auto') and a forced 'detail'
    for url, kind in (("", "auto"), ("https://streeteasy.com/for-rent/hoboken/price:1000-2000", "auto"),
                      ("https://streeteasy.com/for-rent/hoboken/price:1000-2000", "detail")):
        r = client.post("/capture", json={"url": url, "title": "hoboken.html", "kind": kind, "html": WIDE_MAP})
        assert r.status_code == 200 and r.json()["added"] == 0, (url, kind)
    assert Repository().count_listings() == 0
    for path in sorted(glob.glob("data_test/captures/raw-00486-*.json")):     # the real wide-map capture
        cap = json.load(open(path, encoding="utf-8"))
        r = client.post("/capture", json={"url": cap["url"], "title": cap["title"], "kind": "auto",
                                          "html": cap["html"]})
        assert r.json()["added"] == 0
        assert not any(se_parser.is_search_url(l.url) for l in Repository().list_listings())


# ---------------------------------------------------------------------------
# The log-in page keeps the Develop context and never nests a Log in link
# ---------------------------------------------------------------------------
def test_the_login_page_keeps_the_target_group_and_has_no_nested_login_link(locked):
    import re

    html = {"accept": "text/html"}
    r = locked.get("/develop/costs", headers=html, follow_redirects=False)
    assert r.headers["location"] == "/login?next=%2Fdevelop%2Fcosts"
    page = locked.get(r.headers["location"], headers=html).text
    assert re.search(r'<header class="layerbands" data-group="develop"', page)
    assert "/login?next=%2Flogin" not in page                     # no footer link back to itself
    assert 'name="next" value="/develop/costs"' in page
    wrong = locked.post("/login", data={"token": "nope", "next": "/develop/costs"}, headers=html)
    assert wrong.status_code == 401 and 'data-group="develop"' in wrong.text
    assert "/login?next=%2Flogin" not in wrong.text
    plain = locked.get("/login", headers=html).text                 # next=/ -> the Places group
    assert 'data-group="places"' in plain
    assert ">Log in</a>" in locked.get("/", headers=html).text     # other pages still offer it


# ---------------------------------------------------------------------------
# I8: every shipped file is English
# ---------------------------------------------------------------------------
def test_no_cjk_text_in_the_app_the_extension_or_the_tests():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    cjk = re.compile("[%s-%s%s-%s%s-%s]" % tuple(map(chr, (0x3000, 0x9FFF, 0xAC00, 0xD7AF, 0xFF00, 0xFFEF))))   # CJK, Hangul, full-width forms
    hits = []
    for sub in ("nest", "extension", "tests"):
        for f in (root / sub).rglob("*"):
            if f.suffix not in (".py", ".html", ".js", ".css", ".json") or "__pycache__" in f.parts:
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if cjk.search(line):
                    hits.append(f"{f.relative_to(root)}:{n}")
    assert not hits, hits
