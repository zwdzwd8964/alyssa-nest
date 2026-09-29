"""G15.3 — access control, the capture token, the Import fix, and the compare move-in fix.

Guarantees:
- NEST_ACCESS_TOKEN unset (or blank) => everything is open exactly as before.
- Set => the maker's tools (/develop, /dev, /export, capture, search keys, paid discovery, dedup
  actions) need a credential; an HTML GET goes to /login and back, anything else gets 401 JSON;
  Alyssa's everyday pages (and her ribbon 'got it') stay open.
- Every credential form works (session cookie, X-Nest-Token, Bearer); a wrong one never does; the
  cookie is a derived key, never the raw token; rotating the token ends every session.
- /login only ever follows a same-site next; login and wrong header tokens are rate-limited.
- POST /capture's 401 carries CORS headers (so the bookmarklet/extension can say why) and the
  preflight allows X-Nest-Token.
- The bookmarklet carries the token only for a logged-in viewer, on /capture and /intake alike.
- Every registered route is classified in auth.ROUTE_POLICY and classify() agrees with it.
- The Save-As import derives the page's StreetEasy address from the file (never guesses).
- Compare never lets a PARTIAL move-in total win "lowest move-in".
"""
import re
import urllib.error

import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository

TOKEN = "s3cret-Test-token_XYZ"
SE_ORIGIN = "https://streeteasy.com"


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
    """The same client with access control ON (the token is read per request)."""
    monkeypatch.setenv("NEST_ACCESS_TOKEN", TOKEN)
    return client


def _add(repo, addr, rent, **kw):
    l = Listing(address=addr, rent=rent, **kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


def _login(c, token=TOKEN, nxt="/"):
    return c.post("/login", data={"token": token, "next": nxt}, follow_redirects=False)


HTML = {"accept": "text/html,application/xhtml+xml"}

# A small but realistic StreetEasy detail head (attribute order as on the real site).
DETAIL_HEAD = ('<html><head><title>12 at 1210 Bergenline Avenue</title>'
               '<link rel="canonical" href="https://streeteasy.com/building/1210-bergenline-avenue-union_city/12">'
               '</head><body><h1>Rental unit</h1></body></html>')


# ---------------------------------------------------------------------------
# Open when no token is configured
# ---------------------------------------------------------------------------
def test_everything_open_when_token_unset(client):
    assert client.get("/develop/sync").status_code == 200
    assert client.get("/develop/vision/status").status_code == 200
    assert client.get("/export").status_code == 200
    r = client.post("/capture", json={"url": "https://example.com/x", "html": "<html>x</html>"})
    assert r.status_code == 400                       # the shape guard, not an auth refusal
    assert "Log in" not in client.get("/").text        # no login link when access control is off


def test_blank_token_means_open(client, monkeypatch):
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "   ")
    assert client.get("/export").status_code == 200


# ---------------------------------------------------------------------------
# Locked routes refuse without a credential
# ---------------------------------------------------------------------------
def test_locked_html_get_redirects_to_login_and_keeps_the_query(locked):
    r = locked.get("/develop/sync", headers=HTML, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Fdevelop%2Fsync"
    r = locked.get("/develop/vision?listing_id=3&model=x", headers=HTML, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=%2Fdevelop%2Fvision%3Flisting_id%3D3%26model%3Dx"


def test_locked_api_and_posts_get_401_json_and_change_nothing(locked):
    r = locked.get("/export")
    assert r.status_code == 401 and r.json() == {"ok": False, "error": "access token required"}
    assert locked.get("/develop/vision/status").status_code == 401
    assert locked.get("/docs").status_code == 401
    for path in ("/develop/sync", "/develop/engine", "/develop/vision/mine", "/develop/enrich",
                 "/develop/inbox/1/status", "/develop/costs/reprice", "/search",
                 "/duplicates/merge", "/duplicates/dismiss", "/duplicates/split", "/duplicates/confirm"):
        assert locked.post(path, data={}, headers=HTML, follow_redirects=False).status_code == 401, path
    # the key/endpoint writers and the sample loader really did nothing
    before = Repository().get_settings().get("capture_endpoint")
    assert locked.post("/search/keys", data={"brave_api_key": "k"}).status_code == 401
    assert locked.post("/capture/endpoint", data={"capture_endpoint": "https://evil.example/c"}).status_code == 401
    assert locked.post("/dev/load-samples").status_code == 401
    s = Repository().get_settings()
    assert "secret_brave_api_key" not in s and s.get("capture_endpoint") == before
    assert Repository().count_listings() == 0


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------
def test_each_credential_form_works(locked):
    assert locked.get("/export", headers={"X-Nest-Token": TOKEN}).status_code == 200
    assert locked.get("/export", headers={"Authorization": "Bearer " + TOKEN}).status_code == 200
    assert locked.get("/export", headers={"authorization": "bearer " + TOKEN}).status_code == 200
    assert _login(locked).status_code == 303
    assert locked.get("/export").status_code == 200                  # the session cookie
    assert locked.get("/develop/sync", headers=HTML).status_code == 200


def test_wrong_credentials_fail(locked):
    from nest.web import auth

    assert locked.get("/export", headers={"X-Nest-Token": TOKEN + "x"}).status_code == 401
    assert locked.get("/export", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert locked.get("/export", headers={"Authorization": "Basic " + TOKEN}).status_code == 401
    locked.cookies.set(auth.COOKIE_NAME, TOKEN)          # the RAW token is not a valid session
    assert locked.get("/export").status_code == 401
    locked.cookies.set(auth.COOKIE_NAME, "0" * 64)
    assert locked.get("/export").status_code == 401


def test_login_cookie_is_derived_httponly_lax_and_never_the_token(locked):
    import hashlib
    import hmac

    from nest.web import auth

    r = _login(locked, nxt="/develop/costs")
    assert r.status_code == 303 and r.headers["location"] == "/develop/costs"
    sc = r.headers["set-cookie"]
    want = hmac.new(TOKEN.encode(), b"nest-session-v1", hashlib.sha256).hexdigest()
    assert f"{auth.COOKIE_NAME}={want}" in sc
    assert TOKEN not in sc and TOKEN not in r.headers["location"]
    low = sc.lower()
    assert "httponly" in low and "samesite=lax" in low and "max-age=31536000" in low
    assert "secure" not in low                            # plain http (local / tests)
    assert locked.get("/develop/costs", headers=HTML).status_code == 200
    # the token never lands in Alyssa's Memory log either
    for d in Repository().list_decisions(limit=500):
        assert TOKEN not in d.summary and TOKEN not in str(d.payload)


def test_login_cookie_is_secure_behind_an_https_proxy(locked):
    r = locked.post("/login", data={"token": TOKEN, "next": "/"},
                    headers={"X-Forwarded-Proto": "https"}, follow_redirects=False)
    assert r.status_code == 303 and "secure" in r.headers["set-cookie"].lower()


def test_wrong_login_rerenders_with_a_plain_error_and_no_cookie(locked):
    r = _login(locked, token="guess")
    assert r.status_code == 401 and "isn&#39;t right" in r.text
    assert "set-cookie" not in r.headers
    assert locked.get("/export").status_code == 401


def test_unsafe_next_is_neutralized(locked):
    for bad in ("//evil.com", "/\\evil.com", "https://evil.com", "/\t/evil.com", "javascript:alert(1)",
                "evil.com", "", "/\n/evil.com"):
        locked.cookies.clear()
        r = _login(locked, nxt=bad)
        assert r.status_code == 303 and r.headers["location"] == "/", repr(bad)
    locked.cookies.clear()
    assert _login(locked, nxt="/develop/sync?x=1").headers["location"] == "/develop/sync?x=1"
    assert 'href="/"' in locked.get("/login?next=//evil.com").text      # logged in: 'Continue' is safe
    locked.cookies.clear()
    page = locked.get("/login?next=//evil.com").text
    assert 'name="next" value="/"' in page
    assert '"//evil.com"' not in page                  # never rendered as a link/redirect target
    # the form 'next' of an ordinary open route is sanitized too (no open redirect via Alyssa's pages)
    r = locked.post("/map/mode", data={"mode": "transit", "next": "//evil.com"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/map"


# Every handler that follows a form 'next' (the ack is open; the rest are locked, so the maker's
# header token is sent): an off-site target always falls back to the route's own default.
FORM_NEXT_ROUTES = [
    ("/develop/inbox/1/ack", "/", {}),
    ("/develop/inbox/1/status", "/develop/inbox", {"status": "read"}),
    ("/develop/inbox/1/ship", "/develop/inbox", {}),
    ("/map/anchor", "/map", {"lat": "40.7", "lng": "-73.9"}),
    ("/map/toggle", "/map", {}),
    ("/map/mode", "/map", {"mode": "walking"}),
    ("/duplicates/dismiss", "/duplicates", {}),
    ("/duplicates/merge", "/duplicates", {}),
    ("/duplicates/split", "/duplicates", {}),
    ("/duplicates/confirm", "/duplicates", {}),
    ("/develop/vision/stop", "/develop/vision", {}),
]


@pytest.mark.parametrize("path,default,extra", FORM_NEXT_ROUTES)
def test_every_form_next_is_same_site(locked, path, default, extra):
    for bad in ("//evil.com", "/\\evil.com", "https://evil.com", "/\t/evil.com", "javascript:alert(1)"):
        r = locked.post(path, data={**extra, "next": bad}, headers={"X-Nest-Token": TOKEN},
                        follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == default, (path, bad)
    r = locked.post(path, data={**extra, "next": "/top-picks?x=1"}, headers={"X-Nest-Token": TOKEN},
                    follow_redirects=False)
    assert r.headers["location"] == "/top-picks?x=1", path


def test_no_handler_follows_a_raw_form_next():
    """A static backstop for routes added later: every form 'next' goes through auth.safe_next."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "nest" / "web" / "app.py").read_text(encoding="utf-8")
    assert not re.search(r"RedirectResponse\(\s*form\.get\(\s*[\"']next", src)
    assert not re.search(r"form\.get\(\s*[\"']next[\"']\s*\)\s*or", src)


def test_login_is_rate_limited(locked):
    for _ in range(10):
        assert _login(locked, token="wrong").status_code == 401
    r = _login(locked, token="wrong")                    # the 11th wrong try in a minute waits
    assert r.status_code == 429 and "set-cookie" not in r.headers
    # ... but the RIGHT token is never refused: behind Railway's proxy every visitor may share
    # one client address, so a stranger's misses must not lock the maker out of logging in
    r = _login(locked)
    assert r.status_code == 303 and "set-cookie" in r.headers


def test_wrong_header_tokens_are_throttled(locked):
    for _ in range(20):
        assert locked.get("/export", headers={"X-Nest-Token": "guess"}).status_code == 401
    assert locked.get("/export", headers={"X-Nest-Token": "guess"}).status_code == 429
    assert locked.get("/export", headers={"Authorization": "Bearer guess"}).status_code == 429
    assert locked.get("/", headers=HTML).status_code == 200   # Alyssa's pages are unaffected


def test_a_strangers_wrong_tokens_never_lock_out_the_right_one(locked):
    """Every TestClient request shares one client address — exactly what every visitor looks
    like behind a proxy whose forwarded address is not trusted."""
    for _ in range(25):
        locked.get("/export", headers={"X-Nest-Token": "stranger-guess"})
    for _ in range(12):
        _login(locked, token="stranger-guess")
    body = {"url": "https://streeteasy.com/building/x/2a", "html": "<html><body>hi</body></html>",
            "kind": "search"}
    assert locked.get("/export", headers={"X-Nest-Token": TOKEN}).status_code == 200     # hub sync
    assert locked.get("/export", headers={"Authorization": "Bearer " + TOKEN}).status_code == 200
    ok = locked.post("/capture", json=body, headers={"Origin": SE_ORIGIN, "X-Nest-Token": TOKEN})
    assert ok.status_code == 200                                                          # extension
    assert _login(locked).status_code == 303                                              # log-in
    assert locked.get("/export", headers={"X-Nest-Token": TOKEN}).status_code == 200     # cookie + header


def test_the_rate_limiter_forgets_idle_client_addresses(monkeypatch):
    from nest.web import auth

    lim = auth.RateLimiter(2, window=60.0)
    for i in range(5000):
        assert lim.blocked(f"10.0.{i // 256}.{i % 256}") is False
    assert lim._hits == {}                                   # a read-only check never adds a key
    now = [1000.0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])
    for i in range(lim._SWEEP_OVER + 10):
        lim.hit(f"k{i}")
    now[0] += 61                                             # every hit is now outside the window
    assert lim.blocked("k0") is False and "k0" not in lim._hits
    lim.hit("fresh")                                          # the next hit sweeps the idle keys
    assert set(lim._hits) == {"fresh"}
    assert lim.hit("fresh") and not lim.hit("fresh")          # the budget itself still holds


def test_a_short_token_is_warned_about(monkeypatch, caplog):
    from nest.web import auth

    monkeypatch.setenv("NEST_ACCESS_TOKEN", "tiny-Tok")
    with caplog.at_level("WARNING", logger="nest"):
        assert auth.warn_if_weak_token() is True
    assert "only 8 characters" in caplog.text and "tiny-Tok" not in caplog.text   # never logs the token
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "x" * auth.MIN_TOKEN_LENGTH)
    assert auth.warn_if_weak_token() is False


def test_logout_ends_the_session(locked):
    _login(locked)
    assert locked.get("/export").status_code == 200
    r = locked.post("/logout", follow_redirects=False)
    assert r.status_code == 303 and "nest_access=" in r.headers["set-cookie"]
    assert locked.get("/export").status_code == 401


def test_rotating_the_token_ends_every_session(locked, monkeypatch):
    _login(locked)
    assert locked.get("/export").status_code == 200
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "a-brand-new-token")
    assert locked.get("/export").status_code == 401


def test_login_page_when_access_control_is_off(client):
    r = client.get("/login")
    assert r.status_code == 200 and "Access control is off" in r.text
    r = client.post("/login", data={"token": "x", "next": "/memory"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/memory" and "set-cookie" not in r.headers


# ---------------------------------------------------------------------------
# Alyssa's pages stay open
# ---------------------------------------------------------------------------
def test_alyssa_pages_stay_open(locked):
    r = Repository()
    a = _add(r, "1 Main St", 3000)
    b = _add(r, "2 Main St", 3100)
    for path in ("/", "/welcome", "/top-picks", "/map", "/api/map-data", f"/compare?ids={a},{b}",
                 f"/listings/{a}", "/memory", "/fossils", "/duplicates", "/preferences", "/intake",
                 "/capture", "/import", "/search", "/suggestions/new", "/login", "/static/style.css"):
        assert locked.get(path, headers=HTML).status_code == 200, path
    fb = locked.post(f"/listings/{a}/feedback", data={"kind": "like", "reason": "light"},
                     follow_redirects=False)
    assert fb.status_code == 303 and "fb=ok" in fb.headers["location"]
    assert locked.post(f"/listings/{b}/reconsider", follow_redirects=False).status_code == 303
    assert locked.post("/preferences", data={"budget_max": "3500"}, follow_redirects=False).status_code == 303
    assert locked.post("/map/mode", data={"mode": "walk"}, follow_redirects=False).status_code == 303
    assert locked.post("/intake/paste", data={"text": "$2,900 no fee"}).status_code == 200
    sent = locked.post("/suggestions", data={"body": "love the map", "from_path": "/"})
    assert sent.status_code == 200
    assert any(s.body == "love the map" for s in Repository().list_suggestions())


def test_shipped_ribbon_ack_stays_open(locked):
    locked.post("/suggestions", data={"body": "add a map", "from_path": "/"})
    sid = Repository().list_suggestions()[0].id
    r = locked.post(f"/develop/inbox/{sid}/ack", data={"next": "/"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert (Repository().get_suggestion(sid).payload or {}).get("ack_seen")
    # ... while its sibling maker actions stay locked
    assert locked.post(f"/develop/inbox/{sid}/ship", data={}).status_code == 401


def test_nav_marks_develop_tabs_locked_and_offers_log_in(locked, client, monkeypatch):
    page = locked.get("/duplicates", headers=HTML).text
    assert "lockglyph" in page and "Maker only" in page and ">Log in</a>" in page
    _login(locked)
    page = locked.get("/duplicates", headers=HTML).text
    assert "lockglyph" not in page and "Log out" in page
    monkeypatch.delenv("NEST_ACCESS_TOKEN")
    page = client.get("/duplicates").text
    assert "lockglyph" not in page and "Log out" not in page and ">Log in</a>" not in page


# ---------------------------------------------------------------------------
# POST /capture — token-gated with a CORS-carrying 401
# ---------------------------------------------------------------------------
def test_capture_401_carries_cors_and_the_extension_message(locked):
    from nest.web import auth

    body = {"url": "https://streeteasy.com/building/x/2a", "html": "<html><body>hi</body></html>",
            "kind": "search"}
    r = locked.post("/capture", json=body, headers={"Origin": SE_ORIGIN})
    assert r.status_code == 401
    assert r.json() == {"ok": False, "error": auth.CAPTURE_401_MESSAGE}
    assert r.headers["access-control-allow-origin"] == SE_ORIGIN
    assert "X-Nest-Token" in r.headers["access-control-allow-headers"]
    ok = locked.post("/capture", json=body, headers={"Origin": SE_ORIGIN, "X-Nest-Token": TOKEN})
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert ok.headers["access-control-allow-origin"] == SE_ORIGIN


def test_capture_preflight_is_open_and_allows_the_token_header(locked):
    r = locked.options("/capture", headers={"Origin": SE_ORIGIN, "Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Headers": "content-type,x-nest-token"})
    assert r.status_code == 204
    assert r.headers["access-control-allow-origin"] == SE_ORIGIN
    assert "X-Nest-Token" in r.headers["access-control-allow-headers"]


# ---------------------------------------------------------------------------
# Bookmarklets
# ---------------------------------------------------------------------------
def test_bookmarklet_carries_the_token_only_for_a_logged_in_viewer(locked):
    for path in ("/capture", "/intake"):
        page = locked.get(path, headers=HTML)
        assert TOKEN not in page.text and "X-Nest-Token" not in page.text, path
        assert "Log in to get your personal capture bookmarklet" in page.text or \
            ("Log in</a> to get your personal" in page.text), path
    assert 'action="/capture/endpoint"' not in locked.get("/capture", headers=HTML).text
    _login(locked)
    from nest.web import auth

    for path in ("/capture", "/intake"):
        page = locked.get(path, headers=HTML)
        # the capture-only key, never the master token (a bookmarklet runs inside StreetEasy's page)
        assert auth.capture_value(TOKEN) in page.text and "X-Nest-Token" in page.text, path
        assert TOKEN not in page.text, path
        assert "no-store" in page.headers.get("cache-control", ""), path
        assert "capture-only key" in page.text and "drag a fresh one" in page.text, path   # the personal note
    assert 'action="/capture/endpoint"' in locked.get("/capture", headers=HTML).text


def test_the_bookmarklet_key_opens_capture_and_nothing_else(locked, monkeypatch):
    from nest.web import auth

    key = {"X-Nest-Token": auth.capture_value(TOKEN)}
    body = {"url": "https://streeteasy.com/building/x/2a", "html": "<html><body>hi</body></html>",
            "kind": "search"}
    ok = locked.post("/capture", json=body, headers={"Origin": SE_ORIGIN, **key})
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert locked.get("/export", headers=key).status_code == 401
    assert locked.get("/develop/costs", headers={**key, **HTML}, follow_redirects=False).status_code == 303
    assert locked.get("/openapi.json", headers=key).status_code == 401
    assert locked.post("/search/keys", data={"brave_api_key": "k"}, headers=key).status_code == 401
    assert locked.post("/develop/vision/mine", data={}, headers=key).status_code == 401
    assert "secret_brave_api_key" not in Repository().get_settings()
    locked.cookies.set(auth.COOKIE_NAME, auth.capture_value(TOKEN))     # never valid as a session either
    assert locked.post("/capture", json=body).status_code == 401
    # rotating the token revokes the key
    locked.cookies.clear()
    assert locked.post("/capture", json=body, headers=key).status_code == 200
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "rotated-" + TOKEN)
    assert locked.post("/capture", json=body, headers=key).status_code == 401


def test_the_bookmarklet_gives_its_own_401_advice():
    from nest.web.app import build_bookmarklet

    href = build_bookmarklet("https://hub.example/capture", token="k")
    assert "r.status===401" in href and "drag a fresh bookmarklet" in href
    assert "Options" not in href                          # the extension's advice is not for a bookmark


def test_bookmarklet_without_access_control_is_unchanged_and_shared(client):
    Repository().set_setting("capture_endpoint", "https://hub.example/capture")
    cap = client.get("/capture").text
    intake = client.get("/intake").text
    for page in (cap, intake):
        assert "javascript:(function(){" in page and "X-Nest-Token" not in page
        assert "var EP=&#34;https://hub.example/capture&#34;" in page   # the bookmarklet's own target
    # /intake no longer hard-wires the loopback endpoint — it uses the configured one
    assert "http://127.0.0.1:8000/capture" not in intake


def test_build_bookmarklet_is_safe():
    from nest.web.app import build_bookmarklet

    plain = build_bookmarklet("https://hub.example/capture")
    assert "X-Nest-Token" not in plain and plain.startswith("javascript:(function(){")
    tok = build_bookmarklet("https://hub.example/capture", token='a"b%41c')
    assert "'X-Nest-Token':\"a\\\"b%2541c\"" in tok       # json-escaped quote; % survives URL decoding


# ---------------------------------------------------------------------------
# The explicit route table
# ---------------------------------------------------------------------------
def _sample_path(template: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", template)


def test_every_route_is_classified_and_the_rules_agree():
    from nest.web import auth
    from nest.web.app import app

    seen = set()
    for route in app.routes:
        methods = sorted(getattr(route, "methods", None) or ["*"])
        for m in methods:
            if m == "HEAD":
                continue
            key = (m, route.path)
            seen.add(key)
            assert key in auth.ROUTE_POLICY, f"route {key} is not in auth.ROUTE_POLICY — classify it on purpose"
            probe = route.path + "/style.css" if m == "*" else _sample_path(route.path)
            assert auth.classify("GET" if m == "*" else m, probe) == auth.ROUTE_POLICY[key], key
    stale = set(auth.ROUTE_POLICY) - seen
    assert not stale, f"ROUTE_POLICY lists routes that no longer exist: {sorted(stale)}"
    # the Human's decision, spelled out: these must stay open ...
    for key in (("GET", "/"), ("GET", "/memory"), ("POST", "/develop/inbox/{sid}/ack"),
                ("POST", "/listings/{listing_id}/feedback"), ("POST", "/preferences"), ("POST", "/suggestions")):
        assert auth.ROUTE_POLICY[key] == auth.PUBLIC, key
    # ... and these must stay locked
    for key in (("GET", "/export"), ("POST", "/search"), ("POST", "/search/keys"),
                ("POST", "/capture/endpoint"), ("POST", "/dev/load-samples"), ("GET", "/develop/inbox")):
        assert auth.ROUTE_POLICY[key] == auth.ADMIN, key
    assert auth.ROUTE_POLICY[("POST", "/capture")] == auth.CAPTURE


def test_future_routes_under_develop_and_dev_are_locked_by_default():
    from nest.web import auth

    assert auth.classify("GET", "/develop/something-new") == auth.ADMIN
    assert auth.classify("POST", "/dev/anything") == auth.ADMIN
    assert auth.classify("GET", "/develop") == auth.ADMIN
    assert auth.classify("GET", "/developer-notes") == auth.PUBLIC      # a prefix, not a substring
    assert auth.classify("GET", "/develop/inbox/1/ack") == auth.ADMIN   # only the POST ack is open


# ---------------------------------------------------------------------------
# Hub sync with NEST_HUB_TOKEN
# ---------------------------------------------------------------------------
def test_pull_sync_sends_the_hub_token(repo, monkeypatch):
    import nest.sources._http as http

    seen = {}

    def fake(url, headers=None, timeout=12):
        seen["url"], seen["headers"] = url, headers
        return {"listings": [], "max_id": 0}
    monkeypatch.setattr(http, "get_json", fake)
    monkeypatch.setenv("NEST_HUB_TOKEN", "hub-tok")
    services.pull_sync(repo, "https://hub.example", 0)
    assert seen["headers"] == {"X-Nest-Token": "hub-tok"}
    assert "hub-tok" not in seen["url"]                                   # never in the URL
    assert all("hub-tok" not in d.summary and "hub-tok" not in str(d.payload) for d in repo.list_decisions())


def test_hub_401_says_to_set_the_hub_token(client, monkeypatch):
    import nest.sources._http as http

    def refuse(url, headers=None, timeout=12):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
    monkeypatch.setattr(http, "get_json", refuse)
    with pytest.raises(PermissionError, match="NEST_HUB_TOKEN"):
        services.pull_sync(Repository(), "https://hub.example", 0)
    client.post("/develop/sync", data={"hub_url": "https://hub.example"}, follow_redirects=False)
    logged = [d.summary for d in Repository().list_decisions() if d.event_type == "sync"]
    assert any("failed" in s and "NEST_HUB_TOKEN" in s for s in logged)
    assert "the hub needs an access token" in client.get("/develop/sync").text   # the message reaches the page


# ---------------------------------------------------------------------------
# The Import fix — derive the StreetEasy address from the saved file
# ---------------------------------------------------------------------------
def test_derive_url_from_chrome_saved_from_comment():
    from nest.sources.se_url import derive_streeteasy_url

    page = ("<!DOCTYPE html>\n<!-- saved from url=(0084)https://streeteasy.com/building/"
            "130-bay-ridge-parkway-brooklyn/5a?from_map=1 -->\n<html><head></head><body>x</body></html>")
    assert derive_streeteasy_url(page) == \
        "https://streeteasy.com/building/130-bay-ridge-parkway-brooklyn/5a?from_map=1"
    # the saved-from comment wins over a canonical link
    both = page.replace("<head>", '<head><link rel="canonical" href="https://streeteasy.com/building/other/1">')
    assert derive_streeteasy_url(both).startswith("https://streeteasy.com/building/130-bay-ridge-parkway")


def test_derive_url_from_canonical_og_and_ldjson():
    from nest.sources.se_url import derive_streeteasy_url

    assert derive_streeteasy_url(DETAIL_HEAD) == \
        "https://streeteasy.com/building/1210-bergenline-avenue-union_city/12"
    swapped = ('<head><link href="https://www.streeteasy.com/rental/4712345?a=1&amp;b=2" '
               "rel='canonical'></head>")
    assert derive_streeteasy_url(swapped) == "https://www.streeteasy.com/rental/4712345?a=1&b=2"
    og = '<head><meta content="https://streeteasy.com/building/45_11-43-avenue-sunnyside/2l" property="og:url"></head>'
    assert derive_streeteasy_url(og) == "https://streeteasy.com/building/45_11-43-avenue-sunnyside/2l"
    # StreetEasy's real detail ld+json: the Organization url is the bare site root (ignored); the
    # ItemPage names the unit as about.offers.url; 'similar' listings follow in an ItemList.
    ld = ('<script type="application/ld+json">{"@context":"https://schema.org","@graph":['
          '{"@type":"Organization","url":"https://streeteasy.com"},'
          '{"@type":"ItemPage","about":{"@type":"Apartment","offers":{"url":'
          '"https://streeteasy.com/building/378-linden-boulevard-brooklyn/3"}}},'
          '{"@type":"ItemList","itemListElement":[{"item":{"url":'
          '"https://streeteasy.com/building/3320-avenue-h-brooklyn/6f?similarHDP2=1"}}]}]}</script>')
    assert derive_streeteasy_url(ld) == "https://streeteasy.com/building/378-linden-boulevard-brooklyn/3"


def test_derive_url_never_guesses():
    from nest.sources.se_url import derive_streeteasy_url, is_streeteasy_url

    # a real search page has no canonical/og and its ld+json lists MANY listings: ambiguous -> None
    search_ld = ('<script type="application/ld+json">{"@graph":['
                 '{"@type":"Organization","url":"https://streeteasy.com"},'
                 '{"@type":"WebSite","url":"https://streeteasy.com"},'
                 '{"@type":"Apartment","url":"https://streeteasy.com/building/a-brooklyn/1"},'
                 '{"@type":"Apartment","url":"https://streeteasy.com/building/b-brooklyn/2"}]}</script>')
    assert derive_streeteasy_url(search_ld) is None
    assert derive_streeteasy_url('<link rel="canonical" href="https://streeteasy.com/">') is None   # site root
    for bad in ("https://streeteasy.com.evil.com/building/x/1", "https://evil.com/streeteasy.com/x",
                "http://streeteasy.com/building/x/1", "https://user@evil.com/building/x/1",
                "https://streeteasy.com:8443/building/x/1", "//streeteasy.com/building/x/1"):
        assert not is_streeteasy_url(bad), bad
        assert derive_streeteasy_url(f'<link rel="canonical" href="{bad}">') is None, bad
    assert derive_streeteasy_url("") is None and derive_streeteasy_url("<html></html>") is None
    assert is_streeteasy_url("https://www.streeteasy.com/rental/1")


def test_import_with_an_empty_url_now_succeeds(client):
    r = client.post("/capture", json={"url": "", "title": "saved.html", "kind": "auto", "html": DETAIL_HEAD})
    assert r.status_code == 200 and r.json()["ok"] is True
    nothing = client.post("/capture", json={"url": "", "title": "x.html", "kind": "auto",
                                            "html": "<html><body>no address here</body></html>"})
    assert nothing.status_code == 400
    assert "Couldn't find the StreetEasy address inside this file" in nothing.json()["error"]
    # the page shows the server's own message and a log-in path on 401
    page = client.get("/import").text
    assert "j.error" in page and "/login?next=/import" in page


def test_same_origin_import_works_with_the_session_cookie(locked):
    _login(locked)
    r = locked.post("/capture", json={"url": "", "title": "saved.html", "kind": "auto", "html": DETAIL_HEAD})
    assert r.status_code == 200 and r.json()["ok"] is True


# ---------------------------------------------------------------------------
# Compare — a partial move-in total never wins
# ---------------------------------------------------------------------------
def _row(listing_id):
    r = Repository()
    return {"listing": r.get_listing(listing_id), "score": r.latest_score(listing_id), "commute": {}}


def test_partial_move_in_never_wins(repo):
    from nest.web.app import _compare_view

    a = _add(repo, "Complete A", 3000, security_deposit=3000, application_fee=20, tenant_broker_fee=0)
    b = _add(repo, "Partial B", 2000, application_fee=20, tenant_broker_fee=0)       # deposit unknown
    c = _add(repo, "Complete C", 2800, security_deposit=2800, application_fee=20, tenant_broker_fee=0)
    view = _compare_view([_row(a), _row(b), _row(c)])
    move = next(d for d in view["dims"] if d["label"] == "Move-in cost")
    ca, cb, cc = move["cells"]
    assert cb["text"] == "$2,020" and cb["partial"] is True and cb["win"] is False
    assert "deposit" in cb["hint"]
    assert cc["win"] is True and ca["win"] is False and not ca["partial"] and not cc["partial"]


def test_partial_vs_one_complete_marks_no_winner(repo):
    from nest.web.app import _compare_view

    a = _add(repo, "Complete A", 3000, security_deposit=3000, application_fee=20, tenant_broker_fee=0)
    b = _add(repo, "Partial B", 2000)                                                 # fees unknown
    move = next(d for d in _compare_view([_row(a), _row(b)])["dims"] if d["label"] == "Move-in cost")
    assert [c["win"] for c in move["cells"]] == [False, False]      # one complete value: no contest
    assert move["cells"][1]["partial"] is True


def test_upfront_view_is_strict_on_old_scores_and_unknown_rent():
    from nest.scoring.base import ScoreResult
    from nest.web.app import _upfront_view

    old = ScoreResult(total=60, blocked=False, metrics={"upfront_cost": 2000})   # pre-completeness score
    v = _upfront_view(Listing(rent=2000, application_fee=20, tenant_broker_fee=0), old)
    assert v["complete"] is False and "security_deposit" in v["missing"]
    full = ScoreResult(total=60, blocked=False,
                       metrics={"upfront_cost": 4000, "upfront_complete": True,
                                "upfront_breakdown": {"unknown_components": []}})
    assert _upfront_view(Listing(rent=2000), full)["complete"] is True
    assert _upfront_view(Listing(rent=None), full)["complete"] is False              # no first month
    assert _upfront_view(Listing(rent=2000), None)["total"] is None


def test_compare_page_renders_partial_visibly(client):
    r = Repository()
    a = _add(r, "Complete A", 3000, security_deposit=3000, application_fee=20, tenant_broker_fee=0)
    b = _add(r, "Partial B", 2000, application_fee=20, tenant_broker_fee=0)
    html = client.get(f"/compare?ids={a},{b}").text
    assert "+?</sup>" in html and "some costs unknown" in html and "Partial:" in html
