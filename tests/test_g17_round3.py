"""G17 adversarial review, round 3: one regression test per finding (and per test gap) closed."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from nest import config, databases, db, services
from nest.models import Suggestion
from nest.repository import Repository

from test_g17 import HTML, _add, _count, ds  # noqa: F401  (fixture)
from test_g17_review import TWO_CARDS, _rec, _rows, _snapshot_state
from test_g17_round2 import NODE, _fail_registry_saves, _later, _work_path, needs_node

ROOT = Path(__file__).resolve().parents[1]
FUTURE = "2999-01-01T00:00:00+00:00"


def _app():
    from nest.web.app import app
    return app


def _seq(path, table):
    row = _rows(path, "SELECT seq FROM sqlite_sequence WHERE name = ?", (table,))
    return int(row[0][0]) if row else 0


def _path_of(db_id):
    return next(Path(r["path"]) for r in databases.listing()["databases"] if r["id"] == db_id)


# --- 1: the headroom sits above every other dataset's RESERVED sequence, not only its rows ------------
def test_two_empty_datasets_never_share_an_id_block(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    work_b = _work_path()
    c = databases.create_database("Test C")
    c_path = _path_of(c["id"])
    for t in databases.ALIGNED_TABLES:
        assert _seq(c_path, t) >= _seq(work_b, t) + databases.ID_GAP, t
    # a capture and a note pinned to B while everyone switches to C
    go, done, got = threading.Event(), threading.Event(), {}

    def in_flight():
        with db.pinned(work_b):
            go.wait(10)
            r = Repository()
            got["l"] = _add(r, "1 Late Street")
            got["s"] = r.add_suggestion(Suggestion(body="late"))
        done.set()
    t = threading.Thread(target=in_flight)
    t.start()
    databases.switch_database(c["id"])
    go.set()
    assert done.wait(10)
    r = Repository()
    lid, sid = _add(r, "1 New Street"), r.add_suggestion(Suggestion(body="new"))
    assert lid != got["l"] and sid != got["s"]
    with TestClient(_app()) as client:
        assert client.get(f"/listings/{got['l']}", headers=HTML).status_code == 404


def test_a_note_in_flight_from_main_never_shares_an_id_with_working(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    wid = databases.current_id()
    databases.switch_database("main")                     # main has 0 suggestions
    main = db.active_path()
    go, done, got = threading.Event(), threading.Event(), {}

    def in_flight():
        with db.pinned(main):
            go.wait(10)
            got["s"] = Repository().add_suggestion(Suggestion(body="late"))
        done.set()
    t = threading.Thread(target=in_flight)
    t.start()
    databases.switch_database(wid)
    go.set()
    assert done.wait(10)
    assert Repository().add_suggestion(Suggestion(body="new")) != got["s"]


# --- 2: script-driven controls work without requestSubmit (older Safari) --------------------------------
@needs_node
def test_script_controls_fall_back_to_submit_without_request_submit(tmp_path):
    import subprocess
    tpl = ROOT / "nest/web/templates"
    handlers = re.findall(r'onchange="([^"]*requestSubmit[^"]*)"', (tpl / "map.html").read_text(encoding="utf-8"))
    assert len(handlers) == 2
    harness = r"""
const sent = [];
function Form() {}
Form.prototype.submit = function () { sent.push('submit'); };
const self = { form: new Form() };
for (const h of %(handlers)s) { new Function(h).call(self); }
console.log(JSON.stringify(sent));
"""
    p = tmp_path / "r3.js"
    p.write_text(harness % {"handlers": json.dumps(handlers)}, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["submit", "submit"]


# --- 3: phones keep Rename and exactly one switch per row ------------------------------------------------
def test_rename_and_switch_sit_in_the_name_cell_for_phones(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    for label in ("Archive A", "Working B"):
        row = page[page.index(f"<b>{label}</b>"):]
        cell = row[:row.index("</td>")]
        inline = cell[cell.index('class="dsinline"'):]
        assert 'action="/preferences/databases/rename"' in inline, label
        assert ('action="/preferences/databases/switch"' in inline) == (label == "Archive A"), label
    css = (ROOT / "nest/web/static/style.css").read_text(encoding="utf-8")
    assert re.search(r"^\.dsinline \{ display: none; \}", css, re.M)
    blocks = [b[:b.index("\n}\n")] for b in css.split("@media (max-width: 640px)")[1:]]
    block = next(b for b in blocks if ".dsinline" in b)
    assert ".dsinline { display: block" in block
    assert re.search(r"\.dstable \.dsopt, \.dstable \.dsactcol \{ display: none; \}", block)


# --- 4: Follow follows exactly the dataset it names; the button says where it resumes -------------------
class StubHub:
    """A hub that honours ``since`` and ``limit`` and can change (or stop naming) its dataset."""

    def __init__(self, monkeypatch, rows):
        from nest.sources import _http
        self.rows, self.uid, self.calls = rows, None, []
        monkeypatch.setattr(_http, "get_json", self.get)

    def get(self, url, headers=None):
        q = parse_qs(urlparse(url).query)
        since, limit = int(q["since"][0]), int(q["limit"][0])
        self.calls.append((self.uid, since))
        rows = [r for r in self.rows[self.uid] if r["id"] > since][:limit]
        out = {"listings": rows}
        if self.uid:
            out["dataset"] = {"uid": self.uid, "label": "Hub " + self.uid}
        return out


def _recs(ids):
    return [_rec(i, FUTURE) for i in ids]


def test_follow_refuses_a_hub_that_moved_again(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    hub = StubHub(monkeypatch, {"M": _recs(range(1, 4)), "W": _recs(range(11, 13)), "C": _recs(range(21, 24))})
    r = Repository()
    hub.uid = "M"
    services.pull_sync(r, "https://hub.example")
    hub.uid = "W"
    assert services.pull_sync(r, "https://hub.example").get("paused")
    hub.uid = "C"                                              # moves again, no sync in between
    before = _count(config.DB_PATH)
    with TestClient(_app()) as c:
        c.post("/develop/sync", data={"hub_url": "https://hub.example", "follow": "1", "follow_uid": "W"})
    s = Repository().get_settings()
    assert _count(config.DB_PATH) == before and s["sync_hub_dataset_uid"] == "M"
    assert s["sync_hub_paused"]["uid"] == "C" and s["sync_hub_paused"]["label"] == "Hub C"


def test_the_follow_button_says_where_it_resumes(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    hub = StubHub(monkeypatch, {"M": _recs(range(1, 4)), "W": _recs(range(11, 13))})
    r = Repository()
    hub.uid = "M"
    services.pull_sync(r, "https://hub.example")
    hub.uid = "W"
    services.pull_sync(r, "https://hub.example")
    with TestClient(_app()) as c:
        page = c.get("/develop/sync", headers=HTML).text
        assert "from its start" in page and 'name="follow_uid" value="W"' in page
        services.pull_sync(r, "https://hub.example", None, follow=True, follow_uid="W")
        hub.uid = "M"                                          # back to M: paused again
        assert services.pull_sync(r, "https://hub.example").get("paused")
        page = c.get("/develop/sync", headers=HTML).text
    assert "resumes after id 3" in page and "from its start" not in page
    log = [d.summary for d in Repository().list_decisions(limit=50) if d.event_type == "sync"]
    assert any("('Hub W')" in s for s in log)


# --- 5: a hub that stops naming its dataset is a change too; the cursor never freezes -------------------
def test_an_unnamed_hub_after_a_named_one_pauses_then_pulls_everything(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    hub = StubHub(monkeypatch, {"M": _recs(range(1, 4)), None: _recs(range(1, 1205))})
    r = Repository()
    hub.uid = "M"
    services.pull_sync(r, "https://hub.example")
    hub.uid = None
    first = services.pull_sync(r, "https://hub.example")
    assert first.get("paused") and first["added"] == 0
    s = Repository().get_settings()
    assert s["sync_hub_paused"]["uid"] == "" and "older hub" in s["sync_hub_paused"]["label"]
    out = services.pull_sync(r, "https://hub.example", None, follow=True, follow_uid="")
    sinces = [hub.calls[-1][1]]
    while out["pulled"]:
        out = services.pull_sync(r, "https://hub.example")
        sinces.append(hub.calls[-1][1])
        assert not Repository().get_settings().get("sync_hub_paused")
    assert sinces == sorted(set(sinces)) and _count(config.DB_PATH) == 1204
    s = Repository().get_settings()
    services.pull_sync(r, "https://hub.example")
    assert hub.calls[-1][1] == s["last_sync_id"] == 1204                  # the page's cursor is the next one


def test_a_pull_is_never_both_importing_and_paused(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    hub = StubHub(monkeypatch, {"M": _recs(range(1, 4)), "W": _recs(range(11, 13)),
                                None: _recs(range(11, 15))})
    r = Repository()
    hub.uid = "M"
    services.pull_sync(r, "https://hub.example")
    hub.uid = "W"
    services.pull_sync(r, "https://hub.example")
    hub.uid = None
    out = services.pull_sync(r, "https://hub.example")
    paused = Repository().get_settings().get("sync_hub_paused")
    assert (out["added"] == 0 and paused) or (out["added"] and not paused)


# --- 6: a capture still saving during the switch is not 'a second server' -------------------------------
def test_an_in_flight_capture_is_not_reported_but_a_later_write_is(ds):
    main = db.active_path()
    go, done = threading.Event(), threading.Event()

    def in_flight():
        with db.pinned(main):
            go.wait(10)
            _add(Repository(), "1 In Flight Street")
        done.set()
    threading.Thread(target=in_flight).start()
    databases.archive_and_start_new("Archive A", "Working B")
    go.set()
    assert done.wait(10)
    assert not any("second server" in w for w in databases.listing()["warnings"])
    conn = sqlite3.connect(main)
    conn.execute("INSERT INTO listings (address, rent, url, attributes, status, created_at) "
                 "VALUES ('x', 1, '', '{}', 'active', ?)", (_later(10),))
    conn.commit()
    conn.close()
    warnings = databases.listing()["warnings"]
    assert any("1 listing(s) were added to 'Archive A'" in w for w in warnings)


def test_an_old_build_hub_sync_with_old_times_is_still_reported(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("INSERT INTO listings (address, rent, url, attributes, status, created_at) "
                 "VALUES ('x', 1, '', '{}', 'active', '2026-07-02T10:00:00')")
    conn.commit()
    conn.close()
    assert any("were added to 'Archive A'" in w for w in databases.listing()["warnings"])


# --- 7: a missing registry while dataset files exist is a problem, never a silent fallback ---------------
def test_a_moved_registry_is_reported_and_never_replaced(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    assert (Path(db.DATA_DIR) / (databases.REGISTRY_NAME + ".bak")).read_bytes() == reg.read_bytes()
    moved = reg.with_name("moved.json")
    reg.replace(moved)
    try:
        databases._snapshot, databases._last_good = (None, None, None), (None, None)
        prob = databases.nav_state()["problem"]
        assert prob and "missing" in prob and "working" in prob and ".bak" in prob
        for act in (lambda: databases.rename_database("main", "X"), lambda: databases.switch_database("main"),
                    lambda: databases.create_database("Z")):
            with pytest.raises(databases.DatasetError, match="restore"):
                act()
        assert not reg.exists()
        with TestClient(_app()) as c:
            assert "Dataset registry" in c.get("/", headers=HTML).text
    finally:
        moved.replace(reg)
        databases._snapshot = (None, None, None)


def test_a_damaged_registry_names_its_backup_copy(ds):
    databases.create_database("Working")
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    reg.write_text("{ not json", encoding="utf-8")
    databases._snapshot, databases._last_good = (None, None, None), (None, None)
    with pytest.raises(databases.DatasetError) as exc:
        databases.rename_database("main", "X")
    assert "databases.json.bak" in str(exc.value) and "move" not in str(exc.value)


# --- 8: the inbox names a note's dataset and never links into the wrong one -----------------------------
def test_the_inbox_names_the_dataset_of_a_note_from_another_dataset(ds):
    lid = _add(ds, "1 Note Street")
    databases.archive_and_start_new("Archive A", "Working B")
    with TestClient(_app()) as c:
        c.post("/suggestions", data={"body": "great kitchen", "from_path": f"/listings/{lid}", "listing_id": lid},
               headers={"HX-Request": "true", "X-Nest-Dataset": "main"})
        page = c.get("/develop/inbox?show=all", headers=HTML).text
    card = page[page.index("great kitchen") - 2000:page.index("great kitchen") + 2000]
    assert "Archive A" in card and "filed while" in card
    assert f'href="/listings/{lid}"' not in card


# --- 9 / 10: the chip uses the room it has; the pencil stays on row 1 on small phones -----------------
def test_the_chip_has_no_fixed_cap_and_the_groups_shrink_on_phones():
    css = (ROOT / "nest/web/static/style.css").read_text(encoding="utf-8")
    chip = css[css.index(".dbchip {"):]
    chip = chip[:chip.index("}")]
    assert "260px" not in chip and "max-width: min(40vw, 440px)" in chip
    block = css[css.index("@media (max-width: 720px)"):]
    assert re.search(r"\.groups \{ flex: 1 1 0;", block[:block.index("\n}\n")])


# --- 11: an htmx error shows inside the open dialog, or right before its form --------------------------
@needs_node
def test_the_htmx_error_banner_lands_where_the_person_looks(ds, tmp_path):
    import subprocess
    with TestClient(_app()) as c:
        page = c.get("/map", headers=HTML).text
    script = page[page.index("/* G17 (review)"):]
    script = script[:script.index("</script>")]
    harness = r"""
const vm = require('vm');
const log = [];
function Box(name) { this.name = name; this.firstChild = null; }
Box.prototype.insertBefore = function (b, ref) { log.push([this.name, ref ? ref.name : null, b.textContent]); };
const modalbody = new Box('modalbody'), dialog = new Box('dialog'), parent = new Box('parent');
dialog.querySelector = () => modalbody;
const form = new Box('form'); form.parentNode = parent;
const inDialog = { closest: (s) => (s === 'dialog[open]' ? dialog : form) };
const onPage = { closest: (s) => (s === 'dialog[open]' ? null : form) };
const listeners = {};
const ctx = {
  document: { body: { getAttribute: () => '', addEventListener: (t, fn) => { listeners[t] = fn; } },
              addEventListener: () => {}, createElement: () => ({ scrollIntoView: () => log.push(['scrolled']) }),
              querySelector: () => new Box('main') },
  location: { pathname: '/', search: '' }, JSON: JSON,
};
ctx.window = ctx;
vm.createContext(ctx); vm.runInContext(%(js)s, ctx);
const xhr = { status: 500, responseText: 'boom' };
listeners['htmx:responseError']({ detail: { xhr: xhr, elt: inDialog } });
listeners['htmx:responseError']({ detail: { xhr: xhr, elt: onPage } });
console.log(JSON.stringify(log));
"""
    p = tmp_path / "r11.js"
    p.write_text(harness % {"js": json.dumps(script)}, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    log = json.loads(out.stdout)
    assert log == [["modalbody", None, "Request failed (500)"], ["scrolled"],
                   ["parent", "form", "Request failed (500)"], ["scrolled"]]


# --- 12 (S7): the archive's switch and rename are ONE registry save ------------------------------------
def test_an_archive_needs_exactly_two_registry_saves(ds, monkeypatch):
    databases.ensure_registry()
    state = _fail_registry_saves(monkeypatch, set(range(3, 100)))
    databases.archive_and_start_new("Archive", "Working")
    labels = {d["id"]: (d["label"], d["active"]) for d in databases.listing()["databases"]}
    assert labels["main"] == ("Archive", False) and labels["working"][1] is True
    assert state["n"] == 2


# --- 13 (S9): the cursor under a hub that honours since and limit -------------------------------------
def test_a_stale_follow_never_moves_the_cursor_back(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    hub = StubHub(monkeypatch, {"A": _recs(range(1, 9)), "B": _recs(range(11, 13))})
    r = Repository()
    hub.uid = "A"
    while services.pull_sync(r, "https://hub.example", None, limit=3)["pulled"]:
        pass
    hub.uid = "B"
    assert services.pull_sync(r, "https://hub.example", None, limit=3).get("paused")
    hub.uid = "A"                                              # back before anyone followed B
    services.pull_sync(r, "https://hub.example", None, limit=3, follow=True)   # an old page: no follow_uid
    assert hub.calls[-1] == ("A", 8)
    assert Repository().get_settings()["sync_cursors"]["A"] == 8


def test_the_cursor_moves_on_after_following_back(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    rows = {"A": _recs(range(1, 4)), "B": _recs(range(101, 103))}
    hub = StubHub(monkeypatch, rows)
    r = Repository()
    hub.uid = "A"
    services.pull_sync(r, "https://hub.example", None, limit=3)
    hub.uid = "B"
    services.pull_sync(r, "https://hub.example", None, limit=3)
    services.pull_sync(r, "https://hub.example", None, limit=3, follow=True, follow_uid="B")
    rows["A"] = _recs(range(1, 16))
    hub.uid = "A"
    assert services.pull_sync(r, "https://hub.example", None, limit=3).get("paused")
    services.pull_sync(r, "https://hub.example", None, limit=3, follow=True, follow_uid="A")
    sinces = [hub.calls[-1][1]]
    for _ in range(4):
        services.pull_sync(r, "https://hub.example", None, limit=3)
        sinces.append(hub.calls[-1][1])
    assert sinces == [3, 6, 9, 12, 15]


def test_a_retried_pull_never_duplicates_a_urlless_row(ds, monkeypatch):
    ds.set_setting("last_sync_id", 0)
    recs = _recs(range(1, 5))
    recs[1]["url"] = ""
    hub = StubHub(monkeypatch, {"A": recs})
    hub.uid = "A"
    real, n = services.score_and_store, {"n": 0}

    def flaky(*a, **k):
        n["n"] += 1
        if n["n"] == 3:
            raise RuntimeError("scoring failed")
        return real(*a, **k)
    monkeypatch.setattr(services, "score_and_store", flaky)
    with pytest.raises(RuntimeError):
        services.pull_sync(Repository(), "https://hub.example")
    services.pull_sync(Repository(), "https://hub.example", 0)
    assert _rows(config.DB_PATH, "SELECT COUNT(*) FROM listings WHERE url = ''")[0][0] == 1


# --- 14 (S1): a stale no-JS page cannot Create; the archive toast names the source ------------------------
def test_a_stale_no_js_new_form_creates_nothing(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    wid = databases.current_id()
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
        form = page[page.index('action="/preferences/databases/new"'):]
        form = form[:form.index("</form>")]
        assert f'name="expect_active" value="{wid}"' in form
        databases.switch_database("main")
        before = _snapshot_state()
        r = c.post("/preferences/databases/new", data={"label": "Z", "make_active": "1", "expect_active": wid},
                   follow_redirects=False)
        shown = c.get(r.headers["location"], headers=HTML).text
    after = _snapshot_state()
    assert "nothing was created" in shown
    assert after["registry"] == before["registry"] and after["dbs"] == before["dbs"]
    assert databases.current_id() == "main" and not (Path(db.DATA_DIR) / databases.DIR_NAME / "z.db").exists()


def test_a_stale_no_js_archive_says_nothing_was_archived_and_the_toast_names_the_source(ds):
    with TestClient(_app()) as c:
        r = c.post("/preferences/databases/archive", data={"archive_label": "Archive A", "new_label": "Working B"},
                   follow_redirects=False)
        shown = c.get(r.headers["location"], headers=HTML).text.replace("&#39;", "'")
        assert "Archived 'Main' as 'Archive A'" in shown
        wid = databases.current_id()
        databases.switch_database("main")
        r = c.post("/preferences/databases/archive", data={"archive_label": "X", "new_label": "Y",
                                                           "expect_active": wid}, follow_redirects=False)
        assert "nothing was archived" in c.get(r.headers["location"], headers=HTML).text


# --- 15 (S6): the target is re-aligned under the lock just before the switch save ----------------------
def test_writes_that_land_during_a_switch_prepare_are_still_cleared(ds, monkeypatch):
    x = databases.create_database("X")
    x_path = _path_of(x["id"])
    real = databases.prepare
    top = {}

    def prepare_then_capture(path):
        out = real(path)
        if Path(path).resolve() == x_path.resolve():         # main grows while X is being prepared
            conn = sqlite3.connect(config.DB_PATH)
            top["id"] = _seq(x_path, "listings") + 5
            conn.execute("INSERT INTO listings (id, address, rent, url, attributes, status, created_at) "
                         "VALUES (?, 'x', 1, '', '{}', 'active', '2026-10-05T00:00:00')", (top["id"],))
            conn.commit()
            conn.close()
        return out
    monkeypatch.setattr(databases, "prepare", prepare_then_capture)
    databases.switch_database(x["id"])
    assert _seq(x_path, "listings") >= top["id"] + databases.ID_GAP
    assert _add(Repository(), "1 X Street") > top["id"]


# --- 16 (S3): start-up re-aligns the active dataset above an old build's writes ----------------------
def test_startup_lifts_the_active_dataset_above_an_old_builds_writes(ds):
    databases.archive_and_start_new("Archive A", "Working B")
    base = _seq(_work_path(), "listings")
    conn = sqlite3.connect(config.DB_PATH)                                  # an older build, no registry
    for i in range(1, 4):
        conn.execute("INSERT INTO listings (id, address, rent, url, attributes, status, created_at) "
                     "VALUES (?, 'old', 1, '', '{}', 'active', ?)", (base + i, _later(10)))
    conn.commit()
    old_ids = {r[0] for r in conn.execute("SELECT id FROM listings")}
    conn.close()
    with TestClient(_app()) as c:
        c.post("/capture", json={"url": "https://streeteasy.com/for-rent/bayonne", "title": "s",
                                 "kind": "search", "html": TWO_CARDS})
    new_ids = {r[0] for r in _rows(_work_path(), "SELECT id FROM listings")}
    assert new_ids and not new_ids & old_ids


# --- 17 (S11): the vision routes wait for an archive off the event loop -------------------------------
VISION = [
    ("/develop/vision/analyze", {"listing_id": "1"}),
    ("/develop/vision/eval", {}),
    ("/develop/vision/mine", {"engine": "vision_ledger_v1", "model": "gpt-5-mini", "k": "8", "confirm": "1"}),
]


@pytest.mark.parametrize("route,data", VISION)
def test_a_vision_route_during_an_archive_does_not_freeze_the_server(ds, monkeypatch, route, data):
    started, release = threading.Event(), threading.Event()
    real = services.backup_database

    def slow(conn, label):
        if label.endswith("-archive"):
            started.set()
            release.wait(10)
        return real(conn, label)
    monkeypatch.setattr(services, "backup_database", slow)
    with TestClient(_app()) as c:
        ta = threading.Thread(target=lambda: c.post("/preferences/databases/archive",
                                                     data={"archive_label": "A", "new_label": "W"}))
        ta.start()
        assert started.wait(10)
        tv = threading.Thread(target=lambda: c.post(route, data=data, follow_redirects=False))
        tv.start()
        time.sleep(0.5)                                       # the vision request now waits on the lock
        t0 = time.perf_counter()
        assert c.get("/login", headers=HTML).status_code in (200, 303)
        took = time.perf_counter() - t0
        release.set()
        ta.join(30)
        tv.join(30)
    assert took < 3
    # the queued job never slipped in between the archive's create and its activation
    assert databases.current_label() == "W" and not jobs_running()


def jobs_running():
    from nest.vision import jobs
    return jobs.running()


# --- 18 (S20): every vision route says when the dataset changed (no skip) -------------------------------
@pytest.mark.parametrize("route,data", VISION)
def test_every_vision_route_says_the_dataset_changed(ds, monkeypatch, route, data):
    from nest.vision import jobs
    monkeypatch.setattr(jobs, "start", lambda *a, **k: (False, "dataset-changed"))
    with TestClient(_app()) as c:
        r = c.post(route, data=data, follow_redirects=False)
        assert r.status_code == 303 and "stale=1" in r.headers["location"]
        page = c.get(r.headers["location"], headers=HTML).text
    assert "while this request was being sent, so no job was started" in page and "already running" not in page


# --- 19 (S12): the registry read retries, with a literal failure count -----------------------------------
def _flaky(monkeypatch, n):
    real = Path.read_bytes
    fails = {"n": n}

    def flaky(self, *a, **k):
        if self.name == databases.REGISTRY_NAME and fails["n"]:
            fails["n"] -= 1
            raise PermissionError(32, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_bytes", flaky)
    monkeypatch.setattr(databases.time, "sleep", lambda s: None)


def test_a_cold_read_retries_past_two_transient_failures(ds, monkeypatch):
    e = databases.create_database("Working", make_active=True)
    work = (Path(db.DATA_DIR) / e["file"]).resolve()
    databases._snapshot, databases._last_good = (None, None, None), (None, None)
    _flaky(monkeypatch, 2)
    assert db.active_path().resolve() == work


def test_ensure_registry_survives_a_failed_read_back(ds, monkeypatch):
    real = databases._save
    armed = {"on": False}

    def save_then_flake(data):
        real(data)
        if not armed["on"]:
            armed["on"] = True
            _flaky(monkeypatch, 1)
    monkeypatch.setattr(databases, "_save", save_then_flake)
    databases.ensure_registry()                                # no DatasetError
    assert databases.current_label() == "Main"


# --- 20 (S14): main's Created date is its first capture, not today --------------------------------------
def test_the_archive_created_date_is_its_first_capture(ds):
    conn = db.connect(config.DB_PATH)
    conn.execute("INSERT INTO listings (address, rent, url, attributes, status, created_at, first_seen_at, "
                 "last_seen_at) VALUES ('x', 1, '', '{}', 'active', '2026-07-02T10:00:00', "
                 "'2026-07-02T10:00:00', '2026-09-30T10:00:00')")
    conn.commit()
    conn.close()
    databases.archive_and_start_new("Archive A", "Working B")
    reg = json.loads((Path(db.DATA_DIR) / databases.REGISTRY_NAME).read_text(encoding="utf-8"))
    main = next(e for e in reg["databases"] if e["id"] == "main")
    assert main["created_at"].startswith("2026-07-02")
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    row = page[page.index("<b>Archive A</b>"):]
    row = row[:row.index("</tr>")]
    assert "2026-07-02" in row and "2026-09-30" in row
