"""G17 — one regression test (or more) per finding of the adversarial review (2026-10-05).

Each test names the finding it pins (R-numbers follow the review's final list). They use the
same fixture as tests/test_g17.py: switching enabled over a fresh main database.
"""
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nest import config, databases, db, services
from nest.models import Listing
from nest.repository import Repository
from nest.seed import default_preferences

from test_g17 import HTML, SEARCH, _add, _clean, _count, _settings, ds  # noqa: F401  (fixture)

TWO_CARDS = SEARCH.replace("</body>", """<div data-testid="listing-card">
  <div class="ListingDescription-module__title">Apartment in Bayonne</div>
  <a class="addressTextAction" href="https://streeteasy.com/building/78-new-street-bayonne/4">78 New Street #4</a>
  <div class="PriceInfo-module__priceRow">$1,950</div>
  <div class="BedsBathsSqft-module__item">1 bed</div><div class="BedsBathsSqft-module__item">1 bath</div>
</div></body>""")


def _rows(path, sql, params=()):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql, params).fetchall()
    finally:
        c.close()


def _app():
    from nest.web.app import app
    return app


# --- R1: a page from another dataset never acts on a different listing ----------------------
def test_r1_ids_never_repeat_across_datasets(ds):
    ids_main = [_add(ds, f"{i} Old Street") for i in range(3)]
    e = databases.create_database("Working", make_active=True)
    w = _add(Repository(), "1 New Street")
    assert w > max(ids_main)
    databases.switch_database("main")
    m = _add(Repository(), "9 Old Street")
    assert m > w                                           # main moved past Working's ids too


def test_r1_a_page_from_before_a_switch_cannot_act_on_another_dataset(ds):
    lid = _add(ds, "2 Old Street")
    with TestClient(_app()) as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        assert 'data-ds="main"' in page
        databases.archive_and_start_new("Archive A", "Working B")
        r = c.post(f"/listings/{lid}/feedback?_ds=main", data={"kind": "reject", "reason": "x"},
                   headers=HTML, follow_redirects=False)
        assert r.status_code == 409 and "nothing was saved" in r.text
        r = c.post("/preferences", data={"budget_max": "2500"}, headers={"X-Nest-Dataset": "main"})
        assert r.status_code == 409                                          # htmx / fetch header
        miss = c.get(f"/listings/{lid}", headers=HTML)
        assert miss.status_code == 404 and "Working B" in miss.text       # not silently elsewhere
        r = c.post(f"/listings/{lid}/feedback", data={"kind": "like"}, follow_redirects=False)
        assert r.status_code == 303                                         # no _ds: unchanged behaviour
    work = Path(db.DATA_DIR) / databases.listing()["databases"][1]["file"]
    for path in (config.DB_PATH, work):
        assert _rows(path, "SELECT COUNT(*) FROM feedback_events")[0][0] == 0


# --- R2: a refused archive / create changes nothing --------------------------------------------
def _snapshot_state():
    d = Path(db.DATA_DIR)
    reg = d / databases.REGISTRY_NAME
    return {"registry": reg.read_bytes() if reg.exists() else None,
            "dbs": sorted(p.name for p in (d / databases.DIR_NAME).glob("*")) if (d / databases.DIR_NAME).exists() else [],
            "backups": sorted(p.name for p in (d / "backups").glob("*.db")) if (d / "backups").exists() else [],
            "log": _rows(config.DB_PATH, "SELECT COUNT(*) FROM decision_log")[0][0],
            "label": databases.current_label()}


@pytest.mark.parametrize("case", ["same", "case-only", "collides", "job", "pinned"])
def test_r2_a_refused_archive_changes_nothing(ds, monkeypatch, case):
    from nest.vision import jobs
    databases.create_database("Taken")
    args = ("Archive", "Working")
    if case == "same":
        args = ("Old", "Old")
    elif case == "case-only":
        args = ("Old", "old")
    elif case == "collides":
        args = ("Archive", "taken")
    before = _snapshot_state()
    if case == "job":
        monkeypatch.setattr(jobs, "running", lambda: True)
    if case == "pinned":
        monkeypatch.setenv("NEST_DB_PATH", str(config.DB_PATH))
    with pytest.raises(databases.DatasetError):
        databases.archive_and_start_new(*args)
    monkeypatch.delenv("NEST_DB_PATH", raising=False)
    assert _snapshot_state() == before


def test_r2_new_with_use_it_right_away_during_a_job_creates_nothing(ds, monkeypatch):
    from nest.vision import jobs
    before = _snapshot_state()
    monkeypatch.setattr(jobs, "running", lambda: True)
    with pytest.raises(databases.DatasetError, match="vision job"):
        databases.create_database("Working", make_active=True)
    after = _snapshot_state()
    assert after["dbs"] == before["dbs"] and after["label"] == before["label"]


# --- R3: a failed registry save changes nothing, memory included ---------------------------------
def test_r3_a_failed_registry_save_changes_nothing(ds, monkeypatch):
    e = databases.create_database("Working")
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    before = reg.read_bytes()

    def refuse(a, b):
        raise PermissionError(5, "Access is denied")
    with monkeypatch.context() as m:
        m.setattr(databases.os, "replace", refuse)
        m.setattr(databases.time, "sleep", lambda s: None)
        with pytest.raises(databases.DatasetError, match="could not be saved"):
            databases.switch_database(e["id"])
        with pytest.raises(databases.DatasetError):
            databases.rename_database("main", "Renamed")
    assert reg.read_bytes() == before and not reg.with_name(reg.name + ".tmp").exists()
    assert databases.current_label() == "Main" and db.active_path().resolve() == Path(config.DB_PATH).resolve()
    assert not _rows(config.DB_PATH, "SELECT 1 FROM decision_log WHERE summary LIKE '%switched%'")
    out = databases.switch_database(e["id"])
    assert not out.get("noop") and databases.current_label() == "Working"


# --- R4 / R5: hub sync floor and the hub's dataset identity ---------------------------------------
def _hub(monkeypatch, responses):
    from nest.sources import _http
    calls = []

    def fake(url, headers=None):
        calls.append(url)
        return responses.pop(0)
    monkeypatch.setattr(_http, "get_json", fake)
    return calls


def _rec(i, created):
    return {"id": i, "url": f"https://streeteasy.com/building/hub-{i}/1", "address": f"{i} Hub Street",
            "rent": 1800, "created_at": created, "status": "active"}


def test_r4_first_sync_into_a_new_dataset_skips_hub_history(ds, monkeypatch):
    databases.archive_and_start_new("Archive", "Working")
    floor = Repository().get_settings()["sync_not_before"]
    old, new = "2026-07-02T10:00:00+00:00", "2999-01-01T00:00:00+00:00"
    _hub(monkeypatch, [{"listings": [_rec(1, old), _rec(2, old), _rec(3, old), _rec(4, new), _rec(5, new)]}])
    out = services.pull_sync(Repository(), "https://hub.example", 0)
    assert floor and out["added"] == 2 and out["before_floor"] == 3 and out["max_id"] == 5
    assert Repository().get_settings()["last_sync_id"] == 5


def test_r5_sync_pauses_when_the_hub_dataset_changes_and_follows_on_request(ds, monkeypatch):
    calls = _hub(monkeypatch, [
        {"listings": [_rec(i, "2999-01-01T00:00:00+00:00") for i in (1, 2)], "dataset": {"uid": "A", "label": "Hub A"}},
        {"listings": [_rec(9, "2999-01-01T00:00:00+00:00")], "dataset": {"uid": "B", "label": "Hub B"}},
        {"listings": [_rec(i, "2999-01-01T00:00:00+00:00") for i in (1, 9)], "dataset": {"uid": "B", "label": "Hub B"}},
        {"listings": [_rec(5, "2999-01-01T00:00:00+00:00")]},
        {"listings": [_rec(5, "2999-01-01T00:00:00+00:00")]},
    ])
    r = Repository()
    assert services.pull_sync(r, "https://hub.example", 0)["added"] == 2
    paused = services.pull_sync(r, "https://hub.example", 2)
    assert paused.get("paused") and paused["added"] == 0
    s = Repository().get_settings()
    assert s["last_sync_id"] == 2 and s["sync_hub_paused"]["label"] == "Hub B"
    followed = services.pull_sync(r, "https://hub.example", 0, follow=True)
    assert "since=0" in calls[2] and followed["added"] == 1           # 1 already present by url
    assert not Repository().get_settings().get("sync_hub_paused")
    # Round 3: a hub that stops naming its dataset (rolled back to a pre-G17 hub) is a change too.
    again = services.pull_sync(r, "https://hub.example", 9)
    assert again.get("paused") and again["added"] == 0
    assert Repository().get_settings()["sync_hub_paused"]["uid"] == ""
    assert services.pull_sync(r, "https://hub.example", None, follow=True, follow_uid="")["added"] == 1


def test_r5_the_export_feed_names_its_dataset(ds):
    with TestClient(_app()) as c:
        a = c.get("/export").json()["dataset"]
        databases.create_database("Working", make_active=True)
        b = c.get("/export").json()["dataset"]
    assert a["uid"] and b["uid"] and a["uid"] != b["uid"] and b["label"] == "Working"


# --- R6: the daily Google cap holds across datasets ------------------------------------------------
def test_r6_a_switch_does_not_reset_the_daily_google_budget(ds, monkeypatch):
    from nest.models import utcnow_iso
    from nest.sources import routing
    monkeypatch.setenv("NEST_GOOGLE_DAILY_CALL_CAP", "10")
    conn = db.connect(config.DB_PATH)
    for _ in range(10):
        conn.execute("INSERT INTO api_usage (provider, step, google_calls, created_at) VALUES ('google','matrix',1,?)",
                     (utcnow_iso(),))
    conn.commit()
    conn.close()
    databases.create_database("Working", make_active=True)
    assert routing.budget_reached(Repository())


# --- R7: phones keep the four groups; the chip names the dataset in its title -----------------------
def test_r7_the_chip_names_the_dataset_and_wraps_on_phones(ds):
    databases.create_database("Working · from Oct 2026", make_active=True)
    with TestClient(_app()) as c:
        page = c.get("/", headers=HTML).text
    assert 'title="Dataset: Working · from Oct 2026' in page and 'aria-label="Dataset: Working · from Oct 2026' in page
    css = (Path(__file__).resolve().parents[1] / "nest/web/static/style.css").read_text(encoding="utf-8")
    assert ".dbchip { order: 3; flex-basis: 100%" in css and ".dswrap { overflow-x: auto" in css


# --- R8: the pinning middleware itself (async and threadpool endpoints) -----------------------------
def test_r8_a_capture_keeps_its_database_when_a_switch_lands_mid_request(ds, monkeypatch):
    e = databases.create_database("Working")
    real = Repository.add_listing
    state = {"n": 0}

    def add_then_switch(self, listing):
        out = real(self, listing)
        state["n"] += 1
        if state["n"] == 1:
            databases.switch_database(e["id"])
        return out
    monkeypatch.setattr(Repository, "add_listing", add_then_switch)
    with TestClient(_app()) as c:
        r = c.post("/capture", json={"url": "https://streeteasy.com/for-rent/bayonne", "title": "s",
                                     "kind": "search", "html": TWO_CARDS})
    assert r.status_code == 200 and r.json()["database"] == "Main" and r.json()["added"] == 2
    assert _count(config.DB_PATH) == 2 and _count(Path(db.DATA_DIR) / e["file"]) == 0
    assert databases.current_label() == "Working"


def test_r8_a_threadpool_request_keeps_its_database(ds, monkeypatch):
    lid = _add(ds, "3 Old Street")
    e = databases.create_database("Working")
    real = Repository.set_listing_status

    def status_then_switch(self, listing_id, status):
        real(self, listing_id, status)
        databases.switch_database(e["id"])
    monkeypatch.setattr(Repository, "set_listing_status", status_then_switch)
    with TestClient(_app()) as c:
        assert c.post(f"/listings/{lid}/reconsider", follow_redirects=False).status_code == 303
    assert _rows(config.DB_PATH, "SELECT COUNT(*) FROM decision_log WHERE summary LIKE 'Reconsidering%'")[0][0] == 1
    assert _rows(Path(db.DATA_DIR) / e["file"], "SELECT COUNT(*) FROM decision_log WHERE summary LIKE 'Reconsidering%'")[0][0] == 0


# --- R9: core guarantees -------------------------------------------------------------------------
def test_r9_a_new_dataset_copies_the_ACTIVE_one(ds):
    databases.create_database("Working", make_active=True)
    r = Repository()
    r.set_setting("budget_max", 3100)
    p = r.list_preferences()[0]
    r.update_preference_fields(p.id, weight=9.5)
    third = databases.create_database("Third")
    path = Path(db.DATA_DIR) / third["file"]
    assert _settings(path)["budget_max"] == 3100
    assert _rows(path, "SELECT weight FROM preferences WHERE key = ?", (p.key,))[0][0] == 9.5


def test_r9_nest_db_path_beats_an_existing_registry(ds, monkeypatch):
    databases.create_database("Working", make_active=True)
    monkeypatch.setenv("NEST_DB_PATH", str(config.DB_PATH))
    assert db.active_path() == Path(config.DB_PATH) and databases.current_label() == "Main"


def test_r9_create_never_adopts_an_orphan_file(ds):
    databases.ensure_registry()                   # (with no registry, a stray file is a problem: R3-7)
    d = Path(db.DATA_DIR) / databases.DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    orphan = d / "working.db"
    db.init_db(orphan)
    with db.pinned(orphan):
        _add(Repository(), "Orphan Street")
    before = orphan.read_bytes()
    e = databases.create_database("Working")
    assert e["file"] != "databases/working.db" and orphan.read_bytes() == before
    assert _count(Path(db.DATA_DIR) / e["file"]) == 0


@pytest.mark.parametrize("bad", ["C:/x.db", "/x.db", "\\\\host\\share\\x.db", "notes.txt", "a/../../x.db"])
def test_r9_a_registry_entry_outside_the_data_folder_is_refused(ds, bad):
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    reg.write_text(json.dumps({"version": 1, "active": "x", "databases": [
        {"id": "x", "label": "X", "file": bad}]}), encoding="utf-8")
    assert "outside the data folder" in databases.problem()
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()


def test_r9_no_per_database_setting_is_ever_copied(ds):
    for k in databases.PER_DATABASE_SETTINGS:
        ds.set_setting(k, "main-only")
    e = databases.create_database("Working")
    s = _settings(Path(db.DATA_DIR) / e["file"])
    assert all(s.get(k) != "main-only" for k in databases.PER_DATABASE_SETTINGS)


def test_r9_default_labels_follow_the_capture_dates(ds):
    conn = db.connect(config.DB_PATH)
    for d in ("2026-07-02T10:00:00", "2026-08-15T10:00:00", "2026-10-03T10:00:00"):
        conn.execute("INSERT INTO listings (address, rent, url, attributes, status, created_at, first_seen_at, "
                     "last_seen_at) VALUES ('x', 1, '', '{}', 'active', ?, ?, ?)", (d, d, d))
    conn.commit()
    conn.close()
    assert databases.default_labels()["archive"] == "Archive · Jul–Oct 2026"


def test_r9_a_hand_rewritten_registry_is_followed_and_reading_writes_nothing(ds):
    e = databases.create_database("Working")
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    data = json.loads(reg.read_text(encoding="utf-8"))
    data["active"] = e["id"]
    time.sleep(0.02)
    reg.write_text(json.dumps(data), encoding="utf-8")
    assert databases.current_label() == "Working"
    _clean()
    with TestClient(_app()) as c:
        c.get("/", headers=HTML)
    assert not reg.exists()


# --- R10: a transient read error is not remembered ------------------------------------------------
def _flaky_reads(monkeypatch, n):
    real = Path.read_bytes
    fails = {"n": n}

    def flaky(self, *a, **k):
        if self.name == databases.REGISTRY_NAME and fails["n"]:
            fails["n"] -= 1
            raise PermissionError(32, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_bytes", flaky)
    monkeypatch.setattr(databases.time, "sleep", lambda s: None)


def test_r10_a_transient_registry_read_error_is_not_remembered(ds, monkeypatch):
    e = databases.create_database("Working", make_active=True)
    work = (Path(db.DATA_DIR) / e["file"]).resolve()
    # cold start (no good copy yet): the failure is reported for this call only
    databases._snapshot, databases._last_good = (None, None, None), (None, None)
    _flaky_reads(monkeypatch, databases._READ_TRIES)
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()
    assert db.active_path().resolve() == work and databases.problem() is None


def test_r12_a_read_colliding_with_a_save_keeps_the_last_good_registry(ds, monkeypatch):
    e = databases.create_database("Working", make_active=True)
    work = (Path(db.DATA_DIR) / e["file"]).resolve()
    assert databases.current_label() == "Working"                            # warm: a good copy exists
    databases._snapshot = (None, None, None)
    _flaky_reads(monkeypatch, 2 * databases._READ_TRIES)
    assert db.active_path().resolve() == work and databases.problem() is None
    assert db.active_path().resolve() == work and databases.current_label() == "Working"


# --- R11: a capture during a registry problem says so ------------------------------------------------
def test_r11_a_capture_during_a_registry_problem_says_so(ds):
    databases.archive_and_start_new("Archive", "Working")
    (Path(db.DATA_DIR) / databases.REGISTRY_NAME).write_text("{ broken", encoding="utf-8")
    with TestClient(_app()) as c:
        j = c.post("/capture", json={"url": "https://streeteasy.com/for-rent/bayonne", "title": "s",
                                     "kind": "search", "html": SEARCH}).json()
    assert j["database_warning"] and "unreadable" in j["database"]
    assert _count(config.DB_PATH) == 1


# --- R12: a missing active file -------------------------------------------------------------------
def test_r12_archive_with_a_missing_active_file_is_refused_and_others_stay_switchable(ds):
    databases.archive_and_start_new("Archive", "Working")
    third = databases.create_database("Third")
    work = Path(db.DATA_DIR) / databases.listing()["databases"][1]["file"]
    moved = work.with_name("moved-away.db")
    work.rename(moved)
    with pytest.raises(databases.DatasetError, match="missing"):
        databases.archive_and_start_new("A2", "W2")
    assert not work.exists()                                               # never recreated
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    assert f'value="{third["id"]}"' in page and 'value="main"' in page    # switching still offered
    databases.switch_database(third["id"])
    assert databases.problem() is None
    moved.rename(work)


# --- R13: every failure is answered; nothing half-made is left ---------------------------------------
def test_r13_a_damaged_database_is_not_offered_and_is_refused(ds):
    e = databases.create_database("Working")
    (Path(db.DATA_DIR) / e["file"]).write_bytes(b"not a database at all" * 50)
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
        assert f'name="id" value="{e["id"]}"' not in page.split("Rename")[0] or "unreadable" in page
        r = c.post("/preferences/databases/switch", data={"id": e["id"]}, follow_redirects=False)
        assert r.status_code == 303 and "not a readable Nest database" in c.get(r.headers["location"], headers=HTML).text
    assert databases.current_label() == "Main"


def test_r13_a_failed_archive_backup_changes_nothing(ds, monkeypatch):
    before = _snapshot_state()

    def full(conn, label):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(services, "backup_database", full)
    with TestClient(_app()) as c:
        r = c.post("/preferences/databases/archive", data={"archive_label": "A", "new_label": "W"},
                   follow_redirects=False)
        assert r.status_code == 303 and "No space left" in c.get(r.headers["location"], headers=HTML).text
    after = _snapshot_state()
    assert after["dbs"] == before["dbs"] and after["label"] == "Main"


def test_r13_a_failed_create_leaves_no_file(ds, monkeypatch):
    def locked(conn, cfg):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(databases, "write_config", locked)
    with pytest.raises(sqlite3.OperationalError):
        databases.create_database("Working")
    d = Path(db.DATA_DIR) / databases.DIR_NAME
    assert not list(d.glob("*")) and [e["id"] for e in databases.listing()["databases"]] == ["main"]


# --- R14: reading never creates a file -------------------------------------------------------------
def test_r14_the_readonly_opener_never_creates_a_file(tmp_path):
    with pytest.raises(databases.DatasetError):
        databases.open_readonly(tmp_path / "none.db")
    with pytest.raises(databases.DatasetError):
        databases.open_existing(tmp_path / "none.db")
    assert not (tmp_path / "none.db").exists()


# --- R15: a stale request never starts a paid job on the inactive dataset ------------------------------
def test_r15_a_job_from_a_stale_request_is_refused_and_a_job_names_its_dataset(ds):
    from nest.vision import jobs
    main = db.active_path()
    databases.create_database("Working", make_active=True)
    with db.pinned(main):
        ok, why = jobs.start("test", "stale", 1, lambda cancel, bump: None)
    assert not ok and why == "dataset-changed"
    gate = threading.Event()
    ok, snap = jobs.start("test", "pin", 1, lambda cancel, bump: gate.wait(5))
    try:
        assert ok and jobs.dataset_label() == "Working"
        with pytest.raises(databases.DatasetError, match="running on 'Working'"):
            databases.switch_database("main")
    finally:
        gate.set()
        for _ in range(100):
            if not jobs.running():
                break
            time.sleep(0.05)


# --- R16: the page never echoes a message from its URL -------------------------------------------------
def test_r16_a_crafted_message_link_shows_nothing(ds):
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases?msg=Now+using+Fake&err=Evil&f=nope", headers=HTML).text
    assert "Fake" not in page and "Evil" not in page


# --- R17: names that look identical are the same name ----------------------------------------------
def test_r17_invisible_characters_never_make_a_second_name(ds):
    databases.create_database("Working")
    fullwidth = "".join(chr(0xFF21 + ord(ch) - ord("A")) for ch in "WORKING")   # kept ASCII in source (I8 guard)
    for twin in ("Working" + chr(0x200B), chr(0x2066) + "Working", fullwidth):
        with pytest.raises(databases.DatasetError, match="already exists"):
            databases.create_database(twin)


# --- R18: a slow switch never blocks other requests ------------------------------------------------
def test_r18_a_slow_switch_does_not_block_reading_the_active_dataset(ds, monkeypatch):
    e = databases.create_database("Working")
    real = databases.prepare
    monkeypatch.setattr(databases, "prepare", lambda p: (time.sleep(1.5), real(p))[1])
    t = threading.Thread(target=databases.switch_database, args=(e["id"],))
    t.start()
    time.sleep(0.2)
    t0 = time.perf_counter()
    databases.active_path()
    databases.listing()
    took = time.perf_counter() - t0
    t.join(10)
    assert took < 0.5 and databases.current_label() == "Working"


# --- R19: every capture confirmation names the dataset (extension, bookmarklet, import) -----------------
EXT = Path(__file__).resolve().parent.parent / "extension"
NODE = __import__("shutil").which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not available to run the extension JS")


def _node(tmp_path, script):
    import subprocess
    p = tmp_path / "h.js"
    p.write_text(script, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_r19_background_and_toast_name_the_dataset_and_warn(tmp_path):
    script = r"""
const fs = require('fs'), vm = require('vm');
function bg(body) {
  let listener = null;
  const ctx = { chrome: { storage: { sync: { get: (d, cb) => cb(d) }, local: { get: (d, cb) => cb(d) } },
      runtime: { onMessage: { addListener: (fn) => { listener = fn; } } },
      webNavigation: { onHistoryStateUpdated: { addListener: () => {} } }, tabs: { sendMessage: () => {} } },
    fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) }),
    console: console, Promise: Promise, JSON: JSON, String: String, Object: Object };
  vm.createContext(ctx); vm.runInContext(fs.readFileSync(%(bg)s, 'utf8'), ctx);
  return new Promise((res) => listener({ type: 'nest-capture', payload: { url: 'u' } }, {}, res));
}
function toast(reply) {
  const toasts = [];
  const node = () => { const n = { style: {}, remove() {} };
    Object.defineProperty(n, 'textContent', { set(t) { toasts.push({ t: t, n: n }); } }); return n; };
  const ctx = { window: { addEventListener: () => {}, dispatchEvent: () => {} },
    document: { querySelector: (s) => (s.indexOf('listing-card') >= 0 ? {} : null), getElementById: () => null,
      createElement: node, body: {}, documentElement: { outerHTML: '<html></html>', appendChild: () => {} }, title: 't' },
    location: { href: 'https://streeteasy.com/for-rent/nyc', pathname: '/for-rent/nyc' },
    chrome: { runtime: { sendMessage: (m, cb) => cb(reply), onMessage: { addListener: () => {} }, lastError: undefined },
      storage: { onChanged: { addListener: () => {} } } },
    setTimeout: (fn) => setTimeout(fn, 0), clearTimeout: clearTimeout, Set: Set, Event: function () {},
    console: { debug: () => {} } };
  ctx.window.window = ctx.window; vm.createContext(ctx); vm.runInContext(fs.readFileSync(%(ct)s, 'utf8'), ctx);
  return new Promise((r) => setTimeout(() => r(toasts.map((x) => ({ t: x.t, css: x.n.style.cssText || '' }))), 60));
}
(async () => {
  const long = 'Working · from Oct 2026 · Brooklyn-only test with a long name A';
  console.log(JSON.stringify({
    plain: await bg({ ok: true, added: 1, total: 2 }),
    named: await bg({ ok: true, added: 1, total: 2, database: 'Working B', database_warning: 'registry bad' }),
    t1: await toast({ ok: true, added: 1, total: 2, database: 'Working B' }),
    t2: await toast({ ok: true, added: 1, total: 2, database: long }),
    t3: await toast({ ok: true, added: 1, total: 2, database: 'nest.db', database_warning: 'the registry could not be read' }),
  }));
})();
"""
    r = _node(tmp_path, script % {"bg": json.dumps(str(EXT / "background.js")),
                                  "ct": json.dumps(str(EXT / "content.js"))})
    assert r["plain"] == {"ok": True, "added": 1, "total": 2}
    assert r["named"]["database"] == "Working B" and r["named"]["database_warning"] == "registry bad"
    assert r["t1"][0]["t"].endswith("· Working B")
    assert "with a long name A" in r["t2"][0]["t"] or r["t2"][0]["t"].endswith("…")
    assert "registry could not be read" in r["t3"][0]["t"] and "b3261e" in r["t3"][0]["css"]


@needs_node
def test_r19_the_bookmarklet_alert_names_the_dataset(tmp_path):
    from urllib.parse import unquote
    from nest.web.app import build_bookmarklet
    js = unquote(build_bookmarklet("http://127.0.0.1:8964/capture")[len("javascript:"):])
    script = r"""
const vm = require('vm'); const alerts = [];
const ctx = { location: { href: 'https://streeteasy.com/x' }, document: { title: 't', documentElement: { outerHTML: '' } },
  alert: (m) => alerts.push(m), JSON: JSON,
  fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(
    { ok: true, added: 1, enriched: 0, total: 3, database: 'Working B', database_warning: 'check it' }) }) };
vm.createContext(ctx); vm.runInContext(%(js)s, ctx);
setTimeout(() => console.log(JSON.stringify(alerts)), 80);
"""
    alerts = _node(tmp_path, script % {"js": json.dumps(js)})
    assert alerts and "Working B" in alerts[0] and "check it" in alerts[0]


def test_r19_the_import_page_names_the_dataset(ds):
    with TestClient(_app()) as c:
        page = c.get("/import", headers=HTML).text
    assert "j.database" in page and "j.database_warning" in page


# --- R20: what the pages show ----------------------------------------------------------------------
def test_r20_pages_show_the_switch_the_actor_the_spend_and_the_sync_target(ds, monkeypatch):
    conn = db.connect(config.DB_PATH)
    conn.execute("INSERT INTO api_usage (provider, step, estimated_cost, created_at) VALUES ('openai','x',1.25,'2026-10-01')")
    conn.commit()
    conn.close()
    e = databases.create_database("Working B")
    wconn = db.connect(Path(db.DATA_DIR) / e["file"])
    wconn.execute("INSERT INTO api_usage (provider, step, estimated_cost, created_at) VALUES ('openai','x',0.5,'2026-10-01')")
    wconn.commit()
    wconn.close()
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "s3cret-token-value-0123456789")
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
        assert f'name="id" value="{e["id"]}"' in page and "Use this one" in page    # Alyssa can switch
        c.post("/preferences/databases/switch", data={"id": e["id"]}, follow_redirects=False)
    assert _rows(config.DB_PATH, "SELECT COUNT(*) FROM decision_log WHERE summary LIKE '%switched by a visitor%'")[0][0] == 1
    monkeypatch.delenv("NEST_ACCESS_TOKEN")
    with TestClient(_app()) as c:
        costs = c.get("/develop/costs", headers=HTML).text
        assert "Spend by dataset" in costs and "$1.75" in costs and "Working B" in costs
        assert "Pulling into the active dataset <b>Working B</b>" in c.get("/develop/sync", headers=HTML).text
        c.post("/preferences/databases/new", data={"label": "Third", "make_active": "1"})
    assert databases.current_label() == "Third"


def test_r20_a_note_to_the_maker_names_its_dataset(ds):
    databases.create_database("Working B", make_active=True)
    with TestClient(_app()) as c:
        c.post("/suggestions", data={"body": "hello", "from": "/"})
    row = _rows(Path(db.DATA_DIR) / databases.listing()["databases"][1]["file"], "SELECT context FROM suggestions")
    assert row and json.loads(row[0][0])["dataset"] == "Working B"
