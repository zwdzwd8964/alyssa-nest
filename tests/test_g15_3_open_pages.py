"""G15.3 follow-up — no maker-only control on an open page for a logged-out viewer.

With access control ON and no credentials, no open page renders a form action / formaction /
hx-* / fetch() / JS form-action target that auth.classify() locks — such a control could only
hand Alyssa a raw 401. The Import page's POST /capture is the one allowed case, and it carries
a log-in hint. Information stays visible (I2): fold members, conflicts and duplicate pairs are
all still shown; only the buttons are hidden. With access control off, or logged in, every
control is there. No rendered page nests a <form> in another (the HTML parser drops the inner
one, which is how the card's "split" button used to submit the compare form instead).
"""
import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository

TOKEN = "0pen-pages-Token_123"
HTML = {"accept": "text/html,application/xhtml+xml"}


def _add(repo, address, rent=None, score=True, **kw):
    l = Listing(address=address, rent=rent, **kw)
    l.id = repo.add_listing(l)
    if score:
        services.score_and_store(repo, l, log=False)
    return l.id


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("NEST_ACCESS_TOKEN", raising=False)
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


class _Targets(HTMLParser):
    """Every request target a rendered page can fire: form actions (method + formaction),
    hx-* attributes; plus whether any <form> is nested in another (the parser drops it)."""
    HX = {"hx-get": "GET", "hx-post": "POST", "hx-put": "PUT", "hx-patch": "PATCH", "hx-delete": "DELETE"}

    def __init__(self, page_path):
        super().__init__()
        self.page_path = page_path
        self.found = []
        self.depth = 0
        self.nested = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            if self.depth:
                self.nested.append(a.get("action"))
            self.depth += 1
            self.found.append(((a.get("method") or "get").upper(), a.get("action") or self.page_path, "form"))
        if a.get("formaction"):
            for m in ("GET", "POST"):
                self.found.append((m, a["formaction"], "formaction"))
        for key, method in self.HX.items():
            if a.get(key):
                self.found.append((method, a[key], key))

    def handle_endtag(self, tag):
        if tag == "form" and self.depth:
            self.depth -= 1


_FETCH = re.compile(r"""fetch\(\s*['"](/[^'"]*)['"]""")
_JS_ACTION = re.compile(r"""\.action\s*=\s*['"](/[^'"]*)['"]""")


def _page_targets(html, page_path):
    p = _Targets(page_path)
    p.feed(html)
    out = list(p.found)
    for url in _FETCH.findall(html):
        out += [("GET", url, "fetch"), ("POST", url, "fetch")]           # method unknown: check both
    for url in _JS_ACTION.findall(html):
        out.append(("POST", url, "js-action"))
    return out, p.nested


def _locked_targets(html, page_path):
    from nest.web import auth

    targets, nested = _page_targets(html, page_path)
    bad = []
    for method, url, kind in targets:
        if not url.startswith("/"):
            continue                                                     # off-site / javascript: links
        path = url.split("#")[0].split("?")[0] or "/"
        if auth.classify(method, path) != auth.PUBLIC:
            bad.append((method, path, kind))
    return bad, nested


def _seed_everything(c):
    """Folds, duplicate pairs, a rejected listing, a shipped suggestion — every control shows."""
    r = Repository()
    d1 = _add(r, "417 Gregory Ave #2", 1650, bedrooms=1, status="active")    # a genuine fold
    d2 = _add(r, "417 Gregory Ave #2", 1650, bedrooms=1, status="active")
    a1 = _add(r, "207 39th Street", 2000, bedrooms=0, status="active")      # only a flagged pair
    a2 = _add(r, "207 39th Street", 2000, bedrooms=0, status="active")
    full = _add(r, "9 Complete Place", 3000, security_deposit=3000, application_fee=20,
                tenant_broker_fee=0, status="active")
    gone = _add(r, "5 Rejected Row", 2400, status="rejected")
    c.post("/suggestions", data={"body": "ship me", "from_path": "/"})
    sid = Repository().list_suggestions()[0].id
    shipped = c.post(f"/develop/inbox/{sid}/ship", data={}, headers={"X-Nest-Token": TOKEN},
                     follow_redirects=False)
    assert shipped.status_code in (200, 303)
    info = services.compute_dedup(r)
    assert any(set(f) == {d1, d2} for f in info["folds"])
    assert any({x, y} == {a1, a2} for x, y, *_ in info["suggestions"])
    return {"d1": d1, "d2": d2, "a1": a1, "a2": a2, "full": full, "gone": gone}


def _open_pages(ids):
    return ["/", "/?status=all", "/?status=rejected", f"/listings/{ids['d1']}", f"/listings/{ids['gone']}",
            f"/listings/{ids['full']}", "/duplicates", "/search", "/capture", "/intake", "/import",
            "/top-picks", f"/compare?ids={ids['d1']},{ids['a1']},{ids['full']}", "/map", "/preferences",
            "/memory", "/fossils", "/welcome", "/suggestions/new", "/login"]


def test_open_pages_render_no_locked_target_for_a_logged_out_viewer(locked):
    ids = _seed_everything(locked)
    home = locked.get("/", headers=HTML).text
    assert "/develop/inbox/" in home and "/ack" in home                  # the ribbon rendered (and is open)
    for path in _open_pages(ids):
        r = locked.get(path, headers=HTML)
        assert r.status_code == 200, path
        bad, nested = _locked_targets(r.text, path.split("?")[0])
        if path == "/import":
            # the one allowed case: the Save-As import posts to /capture, with a log-in hint
            assert set(bad) <= {("POST", "/capture", "fetch")}, bad
            assert "log in first" in r.text and "/login?next=/import" in r.text
        else:
            assert bad == [], (path, bad)
        assert nested == [], (path, nested)


def test_logged_out_viewer_still_sees_every_fold_member_conflict_and_pair(locked):
    ids = _seed_everything(locked)
    home = locked.get("/", headers=HTML).text
    assert "folded 2 sources" in home and f'href="/listings/{ids["d2"]}"' in home
    assert "split — these aren&#39;t the same" not in home and "split — these aren't the same" not in home
    dup = locked.get("/duplicates", headers=HTML).text
    for key in ("d1", "d2", "a1", "a2"):
        assert f'href="/listings/{ids[key]}"' in dup                     # nothing hidden (I2)
    assert "folded into one card" in dup and "Possible duplicates" in dup
    assert "to confirm, split, merge or dismiss these" in dup and "/login?next=%2Fduplicates" in dup
    for action in ("confirm", "split", "merge", "dismiss"):
        assert f'action="/duplicates/{action}"' not in dup
    search = locked.get("/search", headers=HTML).text
    assert 'action="/search"' not in search and 'action="/search/keys"' not in search
    assert "log in to search" in search and "RentCast" in search          # the sources stay listed


def test_empty_db_home_hides_the_sample_loader_when_logged_out(locked):
    page = locked.get("/", headers=HTML).text
    assert "No places here yet." in page and 'href="/intake"' in page
    assert "/dev/load-samples" not in page and "Load 3 sample listings" not in page
    assert _locked_targets(page, "/") == ([], [])


def test_the_maker_still_gets_every_control(locked):
    page = locked.get("/", headers=HTML).text                            # empty DB, logged in
    locked.post("/login", data={"token": TOKEN, "next": "/"}, follow_redirects=False)
    assert "Load 3 sample listings" in locked.get("/", headers=HTML).text
    ids = _seed_everything(locked)
    home = locked.get("/", headers=HTML).text
    assert f'form="split-{ids["d1"]}"' in home or f'form="split-{ids["d2"]}"' in home
    assert 'action="/duplicates/split"' in home
    bad, nested = _locked_targets(home, "/")
    assert ("POST", "/duplicates/split", "form") in bad and nested == []   # its own form, not nested
    dup = locked.get("/duplicates", headers=HTML).text
    for action in ("confirm", "split", "merge", "dismiss"):
        assert f'action="/duplicates/{action}"' in dup
    search = locked.get("/search", headers=HTML).text
    assert 'action="/search"' in search and 'action="/search/keys"' in search
    assert "No places here yet." in page                                  # (sanity: the first read was empty)


def test_without_access_control_everything_is_as_before(client):
    assert "Load 3 sample listings" in client.get("/").text
    ids = _seed_everything(client)
    home = client.get("/").text
    assert "split — these aren" in home and 'action="/duplicates/split"' in home
    assert 'action="/duplicates/merge"' in client.get("/duplicates").text
    assert 'action="/search/keys"' in client.get("/search").text
    assert "Log in" not in client.get("/duplicates").text
    # the split button now really submits the split (it used to submit the compare form)
    m = re.search(r'<form id="split-(\d+)" method="post" action="/duplicates/split"', home)
    assert m and int(m.group(1)) in (ids["d1"], ids["d2"])


def test_the_card_split_button_splits_the_fold(client):
    ids = _seed_everything(client)
    r = client.post("/duplicates/split", data={"next": "/", "member": [ids["d1"], ids["d2"]]},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert not any(set(f) == {ids["d1"], ids["d2"]} for f in services.compute_dedup(Repository())["folds"])


