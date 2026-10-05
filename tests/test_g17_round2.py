"""G17 — regressions for the second adversarial round (2026-10-05), one block per finding
(S-numbers follow that round's final list), plus a route inventory for the stale-page guard.
"""
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nest import config, databases, db, services, suggestions
from nest.models import Suggestion
from nest.repository import Repository

from test_g17 import HTML, SEARCH, _add, _count, _settings, ds  # noqa: F401  (fixture)
from test_g17_review import TWO_CARDS, _hub, _rec, _rows, _snapshot_state

EXT = Path(__file__).resolve().parent.parent / "extension"
NODE = __import__("shutil").which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not available to run the page JS")


def _app():
    from nest.web.app import app
    return app


def _later(minutes):
    """An ISO time ``minutes`` from now (a row written well after a switch)."""
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _work_path():
    rows = databases.listing()["databases"]
    active = next(r for r in rows if r["active"])
    return Path(active["path"])


def switch_ids(page):
    return set(re.findall(r'action="/preferences/databases/switch"[^>]*>\s*<input type="hidden" name="id" value="([^"]+)"',
                          page))


# --- S1: a stale Datasets page can neither archive nor create ------------------------------------
def test_s1_a_stale_datasets_page_cannot_archive_or_create(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    wid = databases.current_id()
    before = _snapshot_state()
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
        assert f'name="expect_active" value="{wid}"' in page
        databases.switch_database("main")                                   # someone else switches
        before = _snapshot_state()
        r = c.post(f"/preferences/databases/archive?_ds={wid}", data={
            "archive_label": "X", "new_label": "Y", "expect_active": wid}, headers=HTML)
        assert r.status_code == 409
        r = c.post(f"/preferences/databases/new?_ds={wid}", data={"label": "Z", "make_active": "1",
                                                                  "expect_active": wid}, headers=HTML)
        assert r.status_code == 409
        assert c.post(f"/capture/endpoint?_ds={wid}", data={"endpoint": "x"}).status_code == 409
        # without the page stamp, the form's expect_active still refuses (no-JS browsers)
        r = c.post("/preferences/databases/archive", data={"archive_label": "X", "new_label": "Y",
                                                           "expect_active": wid}, follow_redirects=False)
        assert "reload" in c.get(r.headers["location"], headers=HTML).text
    after = _snapshot_state()
    assert after["registry"] == before["registry"] and after["dbs"] == before["dbs"]
    assert after["backups"] == before["backups"]


# --- S2: the stamping script itself (form submit, form.submit(), htmx, fetch, htmx errors) -----------
@needs_node
def test_s2_the_page_script_stamps_every_post(ds, tmp_path):
    import subprocess
    with TestClient(_app()) as c:
        page = c.get("/map", headers=HTML).text
    script = page[page.index("/* G17 (review)"):]
    script = script[:script.index("</script>")]
    harness = r"""
const vm = require('vm');
function Form(method, action) { this.attrs = { method: method, action: action }; this.sent = null; }
Form.prototype.getAttribute = function (k) { return this.attrs[k]; };
Form.prototype.setAttribute = function (k, v) { this.attrs[k] = v; };
Form.prototype.submit = function () { this.sent = this.attrs.action; };
const listeners = {}, bodyListeners = {}, fetched = [], inserted = [];
const ctx = {
  document: {
    body: { getAttribute: (k) => (k === 'data-ds' ? 'main' : null),
            addEventListener: (t, fn) => { bodyListeners[t] = fn; } },
    addEventListener: (t, fn) => { listeners[t] = fn; },
    createElement: () => ({}),
    querySelector: () => ({ insertBefore: (b) => inserted.push(b), firstChild: null }),
  },
  location: { pathname: '/map', search: '', origin: 'http://x' },
  HTMLFormElement: Form, Headers: class { constructor(h) { this.m = Object.assign({}, h); }
    has(k) { return k in this.m; } set(k, v) { this.m[k] = v; } },
  JSON: JSON, Object: Object, String: String, encodeURIComponent: encodeURIComponent,
};
ctx.window = ctx; ctx.window.HTMLFormElement = Form;
ctx.fetch = (u, o) => { fetched.push({ u: u, o: o }); return 'ok'; };
ctx.window.fetch = ctx.fetch;
vm.createContext(ctx); vm.runInContext(%(js)s, ctx);
const a = new Form('post', '/map/mode'); listeners.submit({ target: a });
const b = new Form('post', '/map/anchor#x'); b.submit();
const g = new Form('get', '/map'); listeners.submit({ target: g });
const ev = { detail: { headers: {} } }; bodyListeners['htmx:configRequest'](ev);
ctx.window.fetch('/preferences', { method: 'POST' });
bodyListeners['htmx:responseError']({ detail: { xhr: { status: 409, responseText: JSON.stringify({ error: 'The dataset changed' }) } } });
console.log(JSON.stringify({ a: a.attrs.action, b: b.sent, g: g.attrs.action, h: ev.detail.headers,
  f: fetched[0].o.headers.m, banner: inserted.map((x) => x.textContent) }));
"""
    p = tmp_path / "s2.js"
    p.write_text(harness % {"js": json.dumps(script)}, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["a"] == "/map/mode?_ds=main"
    assert r["b"] == "/map/anchor?_ds=main#x"                                # form.submit() too
    assert r["g"] == "/map"                                                  # GET untouched
    assert r["h"]["X-Nest-Dataset"] == "main" and r["f"]["X-Nest-Dataset"] == "main"
    assert r["banner"] == ["The dataset changed"]


def test_s2_script_driven_controls_use_request_submit():
    # Round 3: requestSubmit() (fires the stamping listener) with submit() only as the fallback
    # for browsers without it (the submit() wrapper in base.html stamps that path).
    tpl = Path(__file__).resolve().parents[1] / "nest/web/templates"
    for name in ("map.html", "sync.html"):
        text = (tpl / name).read_text(encoding="utf-8")
        assert "requestSubmit" in text, name
        for m in re.finditer(r"([\w.]+)\.submit\(\)", text):
            line = text[text.rindex("\n", 0, m.start()) + 1:text.index("\n", m.end())]
            assert f"{m.group(1)}.requestSubmit ?" in line or f"if ({m.group(1)}.requestSubmit)" in line, (name, line)
    base = (tpl / "base.html").read_text(encoding="utf-8")
    assert "HTMLFormElement.prototype.submit" in base


# --- S3: writes that reach an inactive dataset are reported, and ids never clash ---------------------
def test_s3_writes_to_an_inactive_dataset_are_reported_and_cannot_clash(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    conn = sqlite3.connect(config.DB_PATH)                                  # an older build, no registry
    for i in range(3):
        conn.execute("INSERT INTO listings (address, rent, url, attributes, status, created_at) "
                     "VALUES (?, 1, '', '{}', 'active', ?)", (f"{i} Old Build St", _later(10)))
    conn.commit()
    old_ids = [r[0] for r in conn.execute("SELECT id FROM listings")]
    conn.close()
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
        assert "3 listing(s) were added to" in page and "Archive A" in page
        c.post("/capture", json={"url": "https://streeteasy.com/for-rent/bayonne", "title": "s",
                                 "kind": "search", "html": TWO_CARDS})
        new_ids = [r[0] for r in _rows(_work_path(), "SELECT id FROM listings")]
        assert new_ids and not set(new_ids) & set(old_ids)
        assert c.get(f"/listings/{max(old_ids)}", headers=HTML).status_code == 404


# --- S4: phones keep Alyssa's switch inside the name cell -------------------------------------------
def test_s4_the_switch_sits_in_the_name_cell_and_the_chip_wraps_below_960px(ds, monkeypatch):
    e = databases.create_database("Working B")
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "s3cret-token-value-0123456789")
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    row = page[page.index("<b>Working B</b>"):]
    row = row[:row.index("</td>")]
    assert 'class="dsinline"' in row and f'value="{e["id"]}"' in row and 'class="dswrap"' in page
    css = (Path(__file__).resolve().parents[1] / "nest/web/static/style.css").read_text(encoding="utf-8")
    block = css[css.index("@media (max-width: 960px)"):]
    assert ".dbchip { order: 3; flex-basis: 100%" in block[:block.index("}\n}")]
    assert "max-width: 180px" not in css


# --- S5: an archive that fails after its checks; label collisions; defaults; the job checkbox -----------
def test_s5_an_archive_failing_after_its_checks_keeps_the_active_label(ds, monkeypatch):
    from nest.vision import jobs
    calls = {"n": 0}

    def running():
        calls["n"] += 1
        return calls["n"] > 1                         # free at the up-front check, busy afterwards
    monkeypatch.setattr(jobs, "running", running)
    monkeypatch.setattr(jobs, "dataset_label", lambda: "Main")
    backups = lambda: set((Path(db.DATA_DIR) / "backups").glob("nest.pre-main-archive-*.db"))  # noqa: E731
    before = backups()
    with pytest.raises(databases.DatasetError, match="nothing was renamed"):
        databases.archive_and_start_new("Archive", "Working")
    labels = {d["id"]: (d["label"], d["active"]) for d in databases.listing()["databases"]}
    assert labels["main"] == ("Main", True) and labels["working"] == ("Working", False)
    assert len(backups() - before) == 1


def test_s5_an_archive_label_that_collides_changes_nothing(ds):
    databases.create_database("Taken")
    before = _snapshot_state()
    with pytest.raises(databases.DatasetError, match="already exists"):
        databases.archive_and_start_new("taken", "Working")
    assert _snapshot_state() == before


def test_s5_default_labels_skip_a_taken_name_and_archive_works(ds):
    d = databases.default_labels()
    databases.create_database(d["new"])
    d2 = databases.default_labels()
    assert d2["new"] == d["new"] + " (2)"
    databases.archive_and_start_new(d2["archive"], d2["new"])
    assert databases.current_label() == d2["new"]


def test_s5_use_it_right_away_is_disabled_while_a_job_runs(ds, monkeypatch):
    from nest.vision import jobs
    monkeypatch.setattr(jobs, "running", lambda: True)
    monkeypatch.setattr(jobs, "dataset_label", lambda: "Main")
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    assert re.search(r'name="make_active" value="1"\s+disabled', page)


# --- S6: a capture in flight across an archive cannot reuse the new dataset's ids -----------------------
def test_s6_a_capture_in_flight_across_an_archive_cannot_reuse_ids(ds):
    for i in range(3):
        _add(ds, f"{i} Old Street")
    main = db.active_path()
    go, done, got = threading.Event(), threading.Event(), {}

    def in_flight():
        with db.pinned(main):
            go.wait(10)
            r = Repository()
            got["l"] = [_add(r, f"Late {i}") for i in range(2)]
            got["s"] = r.add_suggestion(Suggestion(body="late note"))
            conn = db.connect()
            got["m"] = conn.execute("INSERT INTO listing_media (listing_id, source_url, created_at) "
                                    "VALUES (?, 'u', 'x')", (got["l"][0],)).lastrowid
            conn.commit()
            conn.close()
        done.set()
    t = threading.Thread(target=in_flight)
    t.start()
    databases.archive_and_start_new("Archive A", "Working B")
    go.set()
    done.wait(10)
    r = Repository()
    w = [_add(r, f"New {i}") for i in range(2)]
    ws = r.add_suggestion(Suggestion(body="new note"))
    conn = db.connect()
    wm = conn.execute("INSERT INTO listing_media (listing_id, source_url, created_at) VALUES (?, 'u', 'x')",
                      (w[0],)).lastrowid
    conn.commit()
    conn.close()
    assert not set(w) & set(got["l"]) and ws != got["s"] and wm != got["m"]
    assert min(w) >= max(got["l"]) + 1                                       # headroom above in-flight ids
    assert min(w) >= 1000


# --- S7: all or nothing when a registry save fails ------------------------------------------------------
def _fail_registry_saves(monkeypatch, which):
    real = databases.os.replace
    state = {"n": 0}

    def replace(a, b):
        if str(b).endswith(databases.REGISTRY_NAME):
            state["n"] += 1
            if state["n"] in which:
                raise PermissionError(5, "Access is denied")
        return real(a, b)
    monkeypatch.setattr(databases.os, "replace", replace)
    monkeypatch.setattr(databases.time, "sleep", lambda s: None)
    return state


def test_s7_an_archive_is_all_or_nothing_when_its_activation_save_fails(ds, monkeypatch):
    databases.ensure_registry()
    # saves: (1) create registers 'Working', (2..) the activation save (+ retries) fails
    _fail_registry_saves(monkeypatch, set(range(2, 2 + databases._REPLACE_TRIES)))
    with pytest.raises(databases.DatasetError) as exc:
        databases.archive_and_start_new("Archive", "Working")
    assert "nothing changed" not in str(exc.value) and "nothing was renamed" in str(exc.value)
    labels = {d["id"]: (d["label"], d["active"]) for d in databases.listing()["databases"]}
    assert labels["main"] == ("Main", True)
    assert not _rows(config.DB_PATH, "SELECT 1 FROM decision_log WHERE summary LIKE 'Archived by%'")


def test_s7_a_failed_create_registration_leaves_no_file(ds, monkeypatch):
    databases.ensure_registry()
    with monkeypatch.context() as m:
        state = {"n": 0}
        real = databases.os.replace

        def replace(a, b):
            if str(b).endswith(databases.REGISTRY_NAME):
                raise PermissionError(5, "Access is denied")
            return real(a, b)
        m.setattr(databases.os, "replace", replace)
        m.setattr(databases.time, "sleep", lambda s: None)
        with pytest.raises(databases.DatasetError, match="was not created"):
            databases.create_database("Working")
    assert not list((Path(db.DATA_DIR) / databases.DIR_NAME).glob("*.db"))
    assert databases.create_database("Working")["id"] == "working"


def test_s7_a_briefly_held_registry_is_saved(ds, monkeypatch):
    e = databases.create_database("Working")
    _fail_registry_saves(monkeypatch, {1})
    databases.switch_database(e["id"])
    assert databases.current_label() == "Working"


# --- S8: a note from a stale page names the page's dataset ------------------------------------------------
def test_s8_a_note_from_a_stale_page_names_the_page_dataset(ds):
    lid = _add(ds, "1 Note Street")
    databases.archive_and_start_new("Archive A", "Working B")
    with TestClient(_app()) as c:
        c.post("/suggestions", data={"body": "great kitchen", "from": f"/listings/{lid}", "listing_id": lid},
               headers={"HX-Request": "true", "X-Nest-Dataset": "main"})
        c.post("/suggestions", data={"body": "plain", "from": "/"})
    rows = _rows(_work_path(), "SELECT body, context FROM suggestions ORDER BY id")
    ctx = json.loads(rows[0][1])
    assert ctx["dataset"] == "Archive A" and ctx["dataset_id"] == "main" and ctx["filed_in"] == "Working B"
    assert json.loads(rows[1][1])["dataset"] == "Working B"
    body = suggestions._email_body(Suggestion(body="great kitchen", context=ctx), ctx)
    assert "— dataset: Archive A" in body and "— filed in: Working B" in body


# --- S9: following the hub over HTTP; per-hub cursors; url-less rows never duplicate -------------------------
def test_s9_follow_the_hub_over_http(ds, monkeypatch):
    def page(uid, ids, urlless=()):
        rows = [_rec(i, "2999-01-01T00:00:00+00:00") for i in ids]
        for r in rows:
            if r["id"] in urlless:
                r["url"] = ""
        return {"listings": rows, "dataset": {"uid": uid, "label": "Hub " + uid}}

    ds.set_setting("last_sync_id", 0)
    responses = []
    calls = _hub(monkeypatch, responses)
    with TestClient(_app()) as c:
        responses.append(page("A", [1, 2, 3], urlless=(2,)))
        c.post("/develop/sync", data={"hub_url": "https://hub.example"})
        assert _count(config.DB_PATH) == 3
        responses.append(page("B", [1, 2]))
        c.post("/develop/sync", data={"hub_url": "https://hub.example"})
        sync = c.get("/develop/sync", headers=HTML).text
        assert "Sync is paused" in sync and 'name="follow" value="1"' in sync
        responses.append(page("B", [1, 2]))
        c.post("/develop/sync", data={"hub_url": "https://hub.example", "follow": "1"})
        assert "since=0" in calls[-1]
        s = Repository().get_settings()
        assert not s.get("sync_hub_paused") and s["sync_hub_dataset_uid"] == "B"
        responses.append(page("A", [1, 2, 3], urlless=(2,)))
        c.post("/develop/sync", data={"hub_url": "https://hub.example"})            # paused again
        responses.append(page("A", []))
        c.post("/develop/sync", data={"hub_url": "https://hub.example", "follow": "1"})
        assert "since=3" in calls[-1]                                             # A's own cursor
    assert _rows(config.DB_PATH, "SELECT COUNT(*) FROM listings WHERE url = ''")[0][0] == 1


# --- S10: a stale paste still parses; a real write is refused ---------------------------------------------
def test_s10_a_stale_intake_paste_still_parses(ds):
    with TestClient(_app()) as c:
        databases.create_database("Working", make_active=True)
        r = c.post("/intake/paste", data={"text": "Big 2BR, $3,000/mo"},
                   headers={"HX-Request": "true", "X-Nest-Dataset": "main"})
        assert r.status_code == 200 and "3000" in r.text
        assert c.post("/intake?_ds=main", data={"address": "x"}, headers=HTML).status_code == 409


# --- S11: a job cannot start inside a switch ------------------------------------------------------------
def test_s11_a_job_cannot_start_inside_a_switch(ds, monkeypatch):
    from nest.vision import jobs
    e = databases.create_database("Working")
    main = db.active_path()
    real_save = databases._save
    out = {}

    def save(data):
        if data.get("active") == e["id"] and "t" not in out:
            def start():
                with db.pinned(main):
                    out["r"] = jobs.start("mine", "race", 1, lambda cancel, bump: cancel.wait(2))
            out["t"] = threading.Thread(target=start)
            out["t"].start()
            out["t"].join(0.3)                       # blocked on the dataset lock the switch holds
        return real_save(data)
    monkeypatch.setattr(databases, "_save", save)
    databases.switch_database(e["id"])
    out["t"].join(5)
    assert out["r"] == (False, "dataset-changed")
    assert not jobs.running()


# --- S13: registry encodings ----------------------------------------------------------------------------
def test_s13_a_bom_is_fine_and_utf16_is_reported_not_a_crash(ds):
    databases.archive_and_start_new("A", "B")
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    good = reg.read_bytes()
    reg.write_bytes(b"\xef\xbb\xbf" + good)
    assert databases.current_label() == "B" and databases.problem() is None
    reg.write_bytes(good.decode("utf-8").encode("utf-16"))
    assert "UTF-8" in databases.problem()
    with TestClient(_app()) as c:
        page = c.get("/", headers=HTML)
    assert page.status_code == 200 and "Dataset registry" in page.text
    reg.write_bytes(good)


# --- S14: provenance on the Datasets page --------------------------------------------------------------
def test_s14_the_datasets_page_shows_real_dates_and_current_names(ds):
    conn = db.connect(config.DB_PATH)
    conn.execute("INSERT INTO listings (address, rent, url, attributes, status, created_at, first_seen_at) "
                 "VALUES ('x', 1, '', '{}', 'active', '2026-07-02T10:00:00', '2026-07-02T10:00:00')")
    conn.commit()
    conn.close()
    databases.archive_and_start_new("Archive A", "Working B")
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    assert "2026-07-02" in page and "copied from &#39;Archive A&#39;" in page
    assert "copied from &#39;Main&#39;" not in page


# --- S15: the dataset identity is created once ------------------------------------------------------------
def test_s15_dataset_identity_is_stable_under_concurrency(ds):
    path = db.active_path()
    barrier, uids = threading.Barrier(8), []

    def one():
        conn = db.connect(path)
        try:
            barrier.wait(5)
            uids.append(databases.ensure_identity(conn))
            conn.commit()
        finally:
            conn.close()
    ts = [threading.Thread(target=one) for _ in range(8)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert len(set(uids)) == 1 and _settings(path)["dataset_uid"] == uids[0]


def test_s15_startup_gives_the_active_dataset_its_identity(ds):
    with TestClient(_app()):
        pass
    assert _settings(config.DB_PATH).get("dataset_uid")


# --- S16: dataset routes never block the server -----------------------------------------------------------
@pytest.mark.parametrize("route", ["switch", "archive"])
def test_s16_dataset_routes_do_not_block_other_requests(ds, monkeypatch, route):
    e = databases.create_database("Working")
    started, release = threading.Event(), threading.Event()
    real = databases.prepare

    def slow(path):
        started.set()
        release.wait(10)
        return real(path)
    monkeypatch.setattr(databases, "prepare", slow)
    with TestClient(_app()) as c:
        data = {"id": e["id"]} if route == "switch" else {"archive_label": "A", "new_label": "W"}
        t = threading.Thread(target=lambda: c.post(f"/preferences/databases/{route}", data=data))
        t.start()
        assert started.wait(10)
        t0 = time.perf_counter()
        assert c.get("/login", headers=HTML).status_code in (200, 303)
        took = time.perf_counter() - t0
        release.set()
        t.join(30)
    assert took < 3


# --- S17: the switch forms and the route error answers, precisely ------------------------------------------
def test_s17_switch_forms_are_exactly_the_switchable_datasets(ds):
    databases.archive_and_start_new("Archive", "Working")
    third = databases.create_database("Third")
    work = _work_path()
    moved = work.with_name("moved-away.db")
    work.rename(moved)
    try:
        with TestClient(_app()) as c:
            page = c.get("/preferences/databases", headers=HTML).text
        assert switch_ids(page) == {"main", third["id"]}
        main_row = page[page.index("<b>Archive</b>"):]
        main_row = main_row[:main_row.index("</td>")]
        assert "in use as a fallback" in main_row and "dsactive" not in main_row
    finally:
        moved.rename(work)


def test_s17_a_damaged_dataset_gets_no_switch_form(ds):
    e = databases.create_database("Working")
    (Path(db.DATA_DIR) / e["file"]).write_bytes(b"x" * 2048)
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    assert e["id"] not in switch_ids(page) and "unreadable" in page


def test_s17_a_locked_database_is_answered_not_a_500(ds, monkeypatch):
    e = databases.create_database("Working")
    with TestClient(_app()) as c:
        with monkeypatch.context() as m:
            m.setattr(databases, "read_config", lambda src: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
            r = c.post("/preferences/databases/new", data={"label": "Third"}, follow_redirects=False)
            assert r.status_code == 303 and "database is locked" in c.get(r.headers["location"], headers=HTML).text
        with monkeypatch.context() as m:
            m.setattr(databases, "prepare", lambda p: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
            r = c.post("/preferences/databases/switch", data={"id": e["id"]}, follow_redirects=False)
            assert r.status_code == 303 and "database is locked" in c.get(r.headers["location"], headers=HTML).text
    assert databases.current_id() == "main"
    assert not list((Path(db.DATA_DIR) / databases.DIR_NAME).glob("third*.db"))


# --- S18: a literal oracle for per-database settings; a hand edit is followed with a warm cache ----------------
EXPECTED_PER_DB = {"g9_no_fee_backfilled", "g15_3_signals_derived", "g15_3_rescore_pending", "g16_unit_identity",
                   "vision_corpus_report", "dataset_uid", "sync_not_before", "sync_hub_dataset_uid",
                   "sync_hub_dataset_label", "sync_hub_paused", "sync_cursors"}


def test_s18_per_database_settings_against_a_literal_list(ds):
    assert EXPECTED_PER_DB <= databases.PER_DATABASE_SETTINGS
    for k in EXPECTED_PER_DB:
        ds.set_setting(k, "main-only")
    e = databases.create_database("Working")
    s = _settings(Path(db.DATA_DIR) / e["file"])
    assert all(s.get(k) != "main-only" for k in EXPECTED_PER_DB)


def test_s18_a_hand_edit_is_followed_with_a_warm_cache(ds):
    e = databases.create_database("Working")
    assert databases.current_label() == "Main"                                # warm the snapshot
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    data = json.loads(reg.read_text(encoding="utf-8"))
    data["active"] = e["id"]
    time.sleep(0.05)
    reg.write_text(json.dumps(data, indent=3), encoding="utf-8")
    assert databases.current_label() == "Working"


# --- S19: the read-only opener never uses a file: URI (UNC folders) -------------------------------------------
def test_s19_the_readonly_opener_uses_a_plain_path(ds, monkeypatch):
    real = databases.sqlite3.connect

    def no_uri(target, *a, **k):
        if k.get("uri") or str(target).startswith("file:"):
            raise sqlite3.OperationalError("unable to open database file")
        return real(target, *a, **k)
    monkeypatch.setattr(databases.sqlite3, "connect", no_uri)
    path = db.active_path()
    conn = databases.open_readonly(path)
    conn.close()
    assert databases.stats(path)["unreadable"] is False and databases.read_config(path)["preferences"]


# --- S20: the Vision Lab says when the dataset changed; the import page shows the name ---------------------------
@pytest.mark.parametrize("route,data", [
    ("/develop/vision/mine", {"engine": "vision_ledger_v1", "model": "gpt-5-mini", "k": "8", "confirm": "1"}),
])
def test_s20_a_refused_job_says_the_dataset_changed(ds, monkeypatch, route, data):
    from nest.vision import jobs
    monkeypatch.setattr(jobs, "start", lambda *a, **k: (False, "dataset-changed"))
    with TestClient(_app()) as c:
        r = c.post(route, data=data, follow_redirects=False)
        if r.status_code == 303 and "stale=1" in r.headers["location"]:
            page = c.get(r.headers["location"], headers=HTML).text
            assert "while this request was being sent, so no job was started" in page and "already running" not in page
        else:
            pytest.skip("this route refused earlier (no key / nothing to mine) in the test DB")


@needs_node
def test_s20_the_import_page_message_names_the_dataset(ds, tmp_path):
    import subprocess
    with TestClient(_app()) as c:
        page = c.get("/import", headers=HTML).text
    m = re.search(r"status\.textContent = 'Imported: \+'.*?;\n", page, re.S)
    assert m
    js = "const status = {}; const j = {added: 1, enriched: 0, total: 3, database: 'Working B'};\n" + m.group(0) + \
         "console.log(JSON.stringify(status.textContent));"
    p = tmp_path / "imp.js"
    p.write_text(js, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    assert "Working B" in json.loads(out.stdout)


# --- gap: a route inventory for the stale-page guard ------------------------------------------------------------
def test_every_write_route_is_guarded_or_exempt_by_name(ds):
    from nest.web.app import _DATASET_EXEMPT, app
    writes = sorted({r.path for r in app.routes for m in getattr(r, "methods", ()) or ()
                     if m in ("POST", "PUT", "PATCH", "DELETE")})
    assert set(_DATASET_EXEMPT) <= set(writes)
    with TestClient(_app()) as c:
        for path in writes:
            if path in _DATASET_EXEMPT:
                continue
            url = re.sub(r"\{[^}]+\}", "1", path)
            r = c.post(url + "?_ds=some-other-dataset", headers={"accept": "application/json"})
            assert r.status_code == 409, (path, r.status_code)
