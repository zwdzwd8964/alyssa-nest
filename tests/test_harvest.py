"""Harvest: the link-opener script's search/limit helpers and Chrome-profile detection, and the
Add group's /harvest page that sets up a run and starts the script locally.

The script itself drives a real browser, so its click-per-batch loop is exercised end to end
outside the suite (a fake StreetEasy + headless Edge); here every process start is faked.
"""
import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from nest import config, harvest

tool = harvest.tool()


# --------------------------------------------------------------------------- #
#  The script's helpers                                                         #
# --------------------------------------------------------------------------- #
def test_the_verified_queens_search_is_rebuilt_exactly():
    # The URL that harvested Queens on 2026-10-12 (41 found, 40 within limits).
    assert tool.build_search_url("queens", None, 2000, 1) == \
        "https://streeteasy.com/for-rent/queens/price:-2000%7Cbeds%3C=1"


@pytest.mark.parametrize("args, url", [
    (("Astoria", 1500, 2500, 0), "https://streeteasy.com/for-rent/astoria/price:1500-2500%7Cbeds%3C=0"),
    (("brooklyn", 1800, None, None), "https://streeteasy.com/for-rent/brooklyn/price:1800-"),
    (("Staten Island", None, None, 2), "https://streeteasy.com/for-rent/staten-island/beds%3C=2"),
    (("manhattan", None, None, None), "https://streeteasy.com/for-rent/manhattan"),
])
def test_search_urls(args, url):
    assert tool.build_search_url(*args) == url


@pytest.mark.parametrize("name, slug", [
    ("Hell's Kitchen", "hells-kitchen"), ("Long Island City", "long-island-city"),
    ("  Bedford-Stuyvesant ", "bedford-stuyvesant"), ("Prospect Lefferts Gardens", "prospect-lefferts-gardens"),
])
def test_area_slugs(name, slug):
    assert tool.area_slug(name) == slug


def test_areas_split_on_commas_and_repeats():
    assert tool.split_areas(["Astoria, Long Island City", "sunnyside"]) == \
        ["Astoria", "Long Island City", "sunnyside"]


@pytest.mark.parametrize("row, limits, ok", [
    ({"rent": 1900, "unit_type": "studio"}, (None, 2000, 1), True),
    ({"rent": 1900, "bedrooms": 2.0}, (None, 2000, 1), False),
    ({"rent": 0, "unit_type": "1BR"}, (None, 2000, 1), False),           # unknown rent never matches
    ({"rent": 2100, "unit_type": "1BR"}, (None, 2000, 1), False),
    ({"rent": 1400, "unit_type": "1BR"}, (1500, 2000, 1), False),
    ({"rent": 1900, "unit_type": ""}, (None, 2000, 1), False),           # unknown size with a cap
    ({"rent": 1900, "unit_type": ""}, (None, 2000, None), True),         # no cap: any size
    ({"rent": 3100, "unit_type": "3BR"}, (None, None, None), True),
])
def test_the_local_filter(row, limits, ok):
    assert tool.within(row, *limits) is ok


def test_batches_are_capped_at_five_and_pages_get_a_minimum_dwell():
    # DATA_COLLECTION_NORTH_STAR §6: one click opens at most 5 pages.
    assert tool.MAX_BATCH == 5
    assert tool.clamp_batch(9) == 5 and tool.clamp_batch(0) == 1 and tool.clamp_batch(3) == 3
    assert tool.clamp_dwell(2) == tool.MIN_DWELL and tool.clamp_dwell(15) == 15


def test_the_timed_queue_is_bounded_and_there_is_no_other_unattended_mode():
    """DATA_COLLECTION_NORTH_STAR §6 as amended 2026-10-14 (and the cap on 2026-10-19): a queue the
    maker starts, >= 5 s a page, at most 600 pages a run, slowing down (never speeding up) on failures.
    Nothing else runs alone."""
    assert tool.QUEUE_CAP == 600 and tool.MIN_DWELL == 5 and tool.MAX_PACE == 60
    import sys
    real = sys.argv
    try:
        for cmd in ("open", "harvest"):
            sys.argv = ["open_links.py", cmd, "--auto", "5"]
            with pytest.raises(SystemExit):
                tool.main()
    finally:
        sys.argv = real


def test_with_page_keeps_other_query_parameters():
    assert tool.with_page("https://x/y", 1) == "https://x/y"
    assert tool.with_page("https://x/y?sort_by=se_score&page=2", 5) == "https://x/y?sort_by=se_score&page=5"


def _fake_chrome(tmp_path, endpoint=None, ext_path=None, disabled=False):
    root = tmp_path / "User Data"
    (root / "Profile 5" / "Sync Extension Settings" / "abc").mkdir(parents=True)
    (root / "Profile 10").mkdir(parents=True)
    (root / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Profile 5": {"name": "Work"}, "Profile 10": {"name": "Personal"}}}}), encoding="utf-8")
    ext = {"path": str(ext_path or tool.CAPTURE_EXTENSION_DIR)}
    if disabled:
        ext["disable_reasons"] = [1]
    (root / "Profile 5" / "Secure Preferences").write_text(
        json.dumps({"extensions": {"settings": {"abc": ext}}}), encoding="utf-8")
    (root / "Profile 10" / "Secure Preferences").write_text(
        json.dumps({"extensions": {"settings": {"zzz": {"path": "C:/elsewhere"}}}}), encoding="utf-8")
    if endpoint:
        (root / "Profile 5" / "Sync Extension Settings" / "abc" / "000003.log").write_bytes(
            b"\x00\x01captureEndpoint\x1f\"" + endpoint.encode() + b"\"\x00junk")
    return root


def test_profile_detection_finds_the_extension_and_its_local_endpoint(tmp_path, monkeypatch):
    root = _fake_chrome(tmp_path, endpoint="http://127.0.0.1:8964/capture")
    monkeypatch.setattr(tool, "chrome_user_data", lambda: root)
    assert tool.chrome_profiles() == [{"dir": "Profile 5", "name": "Work",
                                       "endpoint": "http://127.0.0.1:8964/capture", "local": True}]
    assert tool.resolve_profile("chrome", "auto") == "Profile 5"
    assert tool.resolve_profile("chrome", "Profile 10") == "Profile 10"   # an explicit choice wins


def test_profile_detection_reports_the_default_endpoint_and_skips_a_disabled_extension(tmp_path, monkeypatch):
    root = _fake_chrome(tmp_path)
    monkeypatch.setattr(tool, "chrome_user_data", lambda: root)
    assert tool.chrome_profiles() == [{"dir": "Profile 5", "name": "Work", "endpoint": None, "local": False}]
    root = _fake_chrome(tmp_path / "again", endpoint="http://127.0.0.1:8964/capture", disabled=True)
    monkeypatch.setattr(tool, "chrome_user_data", lambda: root)
    assert tool.chrome_profiles() == []


# --------------------------------------------------------------------------- #
#  The /harvest page                                                            #
# --------------------------------------------------------------------------- #
@pytest.fixture
def client(monkeypatch):
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    monkeypatch.setattr(harvest, "_run", None)
    monkeypatch.setattr(harvest, "profiles", lambda: [])
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


class FakeProc:
    def __init__(self, cmd, **kw):
        self.cmd, self.kw, self.code, self.terminated = cmd, kw, None, False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated, self.code = True, 1


def test_the_page_renders_with_the_form_and_the_add_tab(client):
    r = client.get("/harvest")
    assert r.status_code == 200
    for bit in ('name="borough"', 'name="max_rent"', 'name="max_beds"', "More options", "Start harvest",
                'href="/harvest"', "https://streeteasy.com/for-rent/queens/price:-2000%7Cbeds%3C=1"):
        assert bit in r.text


def test_preview_builds_the_urls_and_the_command(client):
    j = client.get("/harvest/preview", params={"borough": "brooklyn", "neighborhoods": "Bushwick, Ridgewood",
                                                "max_rent": "2200", "max_beds": "0"}).json()
    assert j["errors"] == []
    assert j["urls"] == ["https://streeteasy.com/for-rent/bushwick/price:-2200%7Cbeds%3C=0",
                         "https://streeteasy.com/for-rent/ridgewood/price:-2200%7Cbeds%3C=0"]
    assert "--area Bushwick --area Ridgewood" in j["command"] and "--max-rent 2200" in j["command"]


@pytest.mark.parametrize("form, problem", [
    ({"borough": "", "max_rent": "2000"}, "choose a borough"),
    ({"borough": "queens", "min_rent": "2500", "max_rent": "2000"}, "minimum rent is above"),
    ({"borough": "queens", "search_urls": "https://example.com/x"}, "must start with"),
])
def test_start_refuses_a_bad_request(client, form, problem):
    r = client.post("/harvest/start", data=form)
    assert r.status_code == 400 and problem in r.json()["error"]


def test_start_refuses_where_it_cannot_drive_chrome(client, monkeypatch):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    r = client.post("/harvest/start", data={"borough": "queens", "max_rent": "2000"})
    assert r.status_code == 409 and "Railway" in r.json()["error"]
    assert "Railway" in client.get("/harvest").text            # the page says so and offers the command


def test_start_launches_the_script_once_and_stop_ends_it(client, monkeypatch):
    started = []
    monkeypatch.setattr(harvest, "unavailable_reason", lambda: None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(FakeProc(cmd, **kw)) or started[-1])
    r = client.post("/harvest/start", data={"borough": "queens", "max_rent": "2000", "max_beds": "1",
                                            "batch": "9", "dwell": "3", "profile": "Profile 5"})
    assert r.status_code == 200 and r.json()["ok"]
    cmd = started[0].cmd
    assert cmd[3] == "harvest" and cmd[cmd.index("--area") + 1] == "queens"
    assert cmd[cmd.index("--batch") + 1] == "5"                # capped, not 9
    assert float(cmd[cmd.index("--dwell") + 1]) == tool.MIN_DWELL
    assert cmd[cmd.index("--profile") + 1] == "Profile 5"
    assert "--db-path" in cmd and "--status-file" in cmd

    again = client.post("/harvest/start", data={"borough": "queens", "max_rent": "2000"})
    assert again.status_code == 409 and "already running" in again.json()["error"]

    s = client.get("/harvest/status").json()
    assert s["alive"] is True and s["phase"] == "starting"
    assert client.post("/harvest/stop").json()["ok"] is True
    assert started[0].terminated
    s = client.get("/harvest/status").json()
    assert s["alive"] is False and s["phase"] == "stopped" and "stopped from Nest" in s["result"]


def test_status_reads_the_scripts_progress_file(client, monkeypatch):
    started = []
    monkeypatch.setattr(harvest, "unavailable_reason", lambda: None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(FakeProc(cmd, **kw)) or started[-1])
    client.post("/harvest/start", data={"borough": "queens", "max_rent": "2000"})
    cmd = started[0].cmd
    status_file = cmd[cmd.index("--status-file") + 1]
    with open(status_file, "w", encoding="utf-8") as f:
        json.dump({"phase": "search", "waiting": True, "button": "Open the next 5 search pages",
                   "search_pages": 2, "found": 23}, f)
    s = client.get("/harvest/status").json()
    assert s["waiting"] and s["button"] == "Open the next 5 search pages" and s["found"] == 23
    started[0].code = 0
    with open(status_file, "w", encoding="utf-8") as f:
        json.dump({"phase": "done", "found": 41, "matches": 40, "todo": 40, "done": 40, "captured": 40,
                   "result": "finished"}, f)
    past = harvest.history()
    assert past[0]["captured"] == 40 and past[0]["phase"] == "done"
    assert "40 of 40" in client.get("/harvest").text


def test_a_cross_site_post_is_refused(client):
    r = client.post("/harvest/start", data={"borough": "queens"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_every_harvest_route_is_a_maker_tool():
    from nest.web import auth
    for method, path in (("GET", "/harvest"), ("GET", "/harvest/status"), ("POST", "/harvest/start"),
                         ("POST", "/harvest/stop"), ("GET", "/harvest/preview")):
        assert auth.classify(method, path) == auth.ADMIN


def test_all_five_boroughs_and_search_only(client):
    j = client.get("/harvest/preview", params={"borough": "all", "max_rent": "2000", "max_beds": "1",
                                                "search_only": "1"}).json()
    assert [u.split("/for-rent/")[1].split("/")[0] for u in j["urls"]] ==         ["manhattan", "brooklyn", "queens", "bronx", "staten-island"]
    assert "--search-only" in j["command"]
    j = client.get("/harvest/preview", params={"borough": "all", "max_rent": "2000"}).json()
    assert "--search-only" not in j["command"]
    j = client.get("/harvest/preview", params={"borough": "all", "neighborhoods": "Astoria"}).json()
    assert len(j["urls"]) == 1 and "/astoria" in j["urls"][0]       # neighborhoods still win


def test_listings_only_takes_the_stored_listings_with_their_own_page(tmp_path):
    import sqlite3
    db = tmp_path / "w.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE listings (id INTEGER PRIMARY KEY, url TEXT, address TEXT, neighborhood TEXT, "
                "unit_type TEXT, bedrooms REAL, rent REAL, status TEXT)")
    con.executemany("INSERT INTO listings (url, address, unit_type, rent, status) VALUES (?,?,?,?,?)", [
        ("https://streeteasy.com/building/a/1", "1 A St", "studio", 1800, "active"),
        ("https://streeteasy.com/for-rent/queens/price:-2000", "a search page", None, 0, "active"),
        ("https://streeteasy.com/building/b/2", "2 B St", "1BR", 1900, "rejected"),
        ("", "a hand-entered place", "studio", 1500, "active"),
        ("https://streeteasy.com/rental/123", "3 C St", "1BR", 1950, None),
    ])
    con.commit()
    con.close()
    assert [r["address"] for r in tool.stored_listings(db)] == ["1 A St", "3 C St"]


def test_the_listings_only_mode_skips_the_search(client, monkeypatch):
    j = client.get("/harvest/preview", params={"mode": "listings", "borough": "", "max_rent": "2000",
                                                "max_beds": "1"}).json()
    assert j["errors"] == [] and j["urls"] == []
    assert "--listings-only" in j["command"] and "--area" not in j["command"]
    assert "--search-only" not in j["command"]
    started = []
    monkeypatch.setattr(harvest, "unavailable_reason", lambda: None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(FakeProc(cmd, **kw)) or started[-1])
    r = client.post("/harvest/start", data={"mode": "listings", "max_rent": "2000", "max_beds": "1"})
    assert r.status_code == 200 and "--listings-only" in started[0].cmd
    assert 'value="listings"' in client.get("/harvest").text


def test_the_queue_is_the_default_and_reaches_the_command(client, monkeypatch, tmp_path):
    monkeypatch.setattr(harvest, "runs_dir", lambda: tmp_path / "runs")   # no earlier run to prefill from
    page = client.get("/harvest").text
    assert 'name="queue" value="1" checked' in page
    on = client.get("/harvest/preview", params={"borough": "queens", "max_rent": "2000", "queue": "1"}).json()
    off = client.get("/harvest/preview", params={"borough": "queens", "max_rent": "2000"}).json()
    assert "--queue" in on["command"] and "--queue" not in off["command"]
    assert "--dwell 5" in on["command"]


def test_new_jersey_and_five_boroughs_plus_new_jersey(client):
    j = client.get("/harvest/preview", params={"borough": "nyc+nj", "max_rent": "2000", "max_beds": "1"}).json()
    assert [u.split("/for-rent/")[1].split("/")[0] for u in j["urls"]] == \
        ["manhattan", "brooklyn", "queens", "bronx", "staten-island", "new-jersey"]
    j = client.get("/harvest/preview", params={"borough": "new jersey", "max_rent": "2000", "max_beds": "1"}).json()
    assert j["urls"] == ["https://streeteasy.com/for-rent/new-jersey/price:-2000%7Cbeds%3C=1"]
    page = client.get("/harvest").text
    assert 'value="nyc+nj"' in page and 'value="new jersey"' in page


def _fake_hub(dataset="NYC + NJ under $2000 · Oct 2026", token="tok"):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    got = []

    class Hub(BaseHTTPRequestHandler):
        def _ok(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._ok(f"<span class=chip>DATASET {dataset}</span>".encode("utf-8"), "text/html; charset=utf-8")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))   # read first: no reset race
            if self.headers.get("X-Nest-Token") != token:
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            got.append(json.loads(body))
            self._ok(json.dumps({"ok": True, "added": 1, "enriched": 0, "database": dataset}).encode(),
                     "application/json")

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, got


def _archive(tmp_path):
    arch = tmp_path / "archive"
    arch.mkdir()
    pages = [("20261019-100000-a", "https://streeteasy.com/building/a/1", "old"),
             ("20261019-100500-b", "https://streeteasy.com/building/a/1", "new"),
             ("20261019-101000-c", "https://streeteasy.com/rental/77", "x"),
             ("20261019-101500-d", "https://streeteasy.com/for-rent/new-jersey/price:-2000", "a search page")]
    for name, url, html in pages:
        (arch / f"{name}.json").write_text(json.dumps({"url": url, "title": "", "kind": "auto", "html": html}),
                                           encoding="utf-8")
    return arch


def _replay(*argv):
    import sys
    real = sys.argv
    sys.argv = ["open_links.py", "replay", *argv]
    try:
        return tool.main()
    finally:
        sys.argv = real


def test_replay_sends_the_newest_listing_pages_with_the_token(tmp_path, monkeypatch):
    srv, got = _fake_hub()
    arch = _archive(tmp_path)
    monkeypatch.setattr(tool, "time", type("T", (), {"sleep": staticmethod(lambda s: None)}))
    monkeypatch.setenv("HUBTOK", "tok")
    url = f"http://127.0.0.1:{srv.server_address[1]}/capture"
    assert _replay(str(arch), "--to", url, "--token-env", "HUBTOK", "--dry-run") == 0 and got == []
    assert _replay(str(arch), "--to", url, "--token-env", "HUBTOK",
                   "--expect-dataset", "NYC + NJ under $2000 · Oct 2026") == 0
    assert sorted((g["url"], g["html"]) for g in got) == [
        ("https://streeteasy.com/building/a/1", "new"),          # the newest copy, search pages left out
        ("https://streeteasy.com/rental/77", "x")]
    srv.shutdown()


def test_replay_refuses_a_wrong_dataset_or_token_and_honours_a_list(tmp_path, monkeypatch):
    srv, got = _fake_hub(dataset="Archive · Jul–Oct 2026")
    arch = _archive(tmp_path)
    monkeypatch.setattr(tool, "time", type("T", (), {"sleep": staticmethod(lambda s: None)}))
    url = f"http://127.0.0.1:{srv.server_address[1]}/capture"
    monkeypatch.setenv("HUBTOK", "tok")
    assert _replay(str(arch), "--to", url, "--token-env", "HUBTOK",
                   "--expect-dataset", "NYC + NJ under $2000 · Oct 2026") == 1 and got == []
    monkeypatch.setenv("HUBTOK", "wrong")
    assert _replay(str(arch), "--to", url, "--token-env", "HUBTOK") == 1 and got == []
    monkeypatch.setenv("HUBTOK", "tok")
    lst = tmp_path / "list.txt"
    lst.write_text("https://streeteasy.com/rental/77\tsome label\nhttps://streeteasy.com/building/zz/9\n",
                   encoding="utf-8")
    assert _replay(str(arch), "--to", url, "--token-env", "HUBTOK", "--from-list", str(lst)) == 0
    assert [g["url"] for g in got] == ["https://streeteasy.com/rental/77"]
    srv.shutdown()


def test_skipping_neighborhoods(client):
    rows = [{"neighborhood": "Bayonne"}, {"neighborhood": "fort lee"}, {"neighborhood": "Union City"},
            {"neighborhood": None}]
    kept, skipped = tool.skip_by_neighborhood(rows, "Bayonne, Fort Lee")
    assert skipped == 2 and [r["neighborhood"] for r in kept] == ["Union City", None]
    assert tool.skip_by_neighborhood(rows, "")[1] == 0
    j = client.get("/harvest/preview", params={"mode": "listings", "max_rent": "2000",
                                                "skip_neighborhoods": " Bayonne ,Fort Lee,, "}).json()
    assert '--skip-neighborhoods "Bayonne, Fort Lee"' in j["command"] or \
        "--skip-neighborhoods 'Bayonne, Fort Lee'" in j["command"]
    assert 'name="skip_neighborhoods"' in client.get("/harvest").text
