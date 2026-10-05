"""G17 — several databases ("datasets"), ONE global active one.

The Human's decisions (2026-10-05) these tests pin:
- No registry = exactly the pre-G17 behaviour; NEST_DB_PATH pins one database (no switching).
- ONE global active database; a switch moves every page, score and capture to it, and a
  capture lands only in the active database, which the confirmation names.
- A request (and a background job) keeps the database it started on, even across a switch.
- "Archive" / "working" are labels: every database is writable and can be renamed.
- A new database copies preferences and settings (not another database's migration markers;
  the hub-sync position IS copied).
- Switching is open to Alyssa; creating, renaming and archiving need the token when one is set.
- Nothing is ever deleted; an unreadable registry is never overwritten.
"""
import json
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nest import config, databases, db, services
from nest.models import Listing
from nest.repository import Repository
from nest.seed import default_preferences

HTML = {"accept": "text/html,application/xhtml+xml"}


def _clean():
    d = Path(db.DATA_DIR)
    for name in (databases.REGISTRY_NAME, databases.REGISTRY_NAME + ".tmp"):
        (d / name).unlink(missing_ok=True)
    shutil.rmtree(d / databases.DIR_NAME, ignore_errors=True)
    databases._snapshot = (None, None, None)


@pytest.fixture
def ds(monkeypatch):
    """Switching enabled (NEST_DB_PATH unset) over a fresh main database with preferences."""
    from conftest import safe_unlink_db
    monkeypatch.delenv("NEST_DB_PATH", raising=False)
    _clean()
    safe_unlink_db(config.DB_PATH)
    r = Repository()
    for p in default_preferences():
        r.upsert_preference(p)
    r.set_setting("budget_max", 2000)
    r.set_setting("last_sync_id", 777)
    r.set_setting("g16_unit_identity", "2026-10-01T00:00:00+00:00")
    yield r
    _clean()


def _count(path, sql="SELECT COUNT(*) FROM listings"):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def _settings(path):
    c = sqlite3.connect(path)
    try:
        return {k: json.loads(v) for k, v in c.execute("SELECT key, value FROM settings")}
    finally:
        c.close()


def _add(repo, address, rent=1800):
    l = Listing(address=address, rent=rent, url=f"https://streeteasy.com/building/{address.replace(' ', '-').lower()}/1")
    l.id = repo.add_listing(l)
    return l.id


SEARCH = """<html><body><div data-testid="listing-card">
  <div class="ListingDescription-module__title">Apartment in Bayonne</div>
  <a class="addressTextAction" href="https://streeteasy.com/building/77-new-street-bayonne/2">77 New Street #2</a>
  <div class="PriceInfo-module__priceRow">$1,900</div>
  <div class="BedsBathsSqft-module__item">1 bed</div><div class="BedsBathsSqft-module__item">1 bath</div>
</div></body></html>"""


# --- single database: exactly as before ---------------------------------------------
def test_without_a_registry_nest_uses_nest_db_as_before(ds):
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()
    assert databases.current_label() == "Main" and databases.problem() is None
    state = databases.listing()
    assert not state["registered"] and len(state["databases"]) == 1 and state["databases"][0]["active"]
    assert not (Path(db.DATA_DIR) / databases.REGISTRY_NAME).exists()      # reading writes nothing


def test_nest_db_path_pins_one_database_and_refuses_changes(ds, monkeypatch):
    monkeypatch.setenv("NEST_DB_PATH", str(config.DB_PATH))
    with pytest.raises(databases.DatasetError):
        databases.create_database("Working")
    with pytest.raises(databases.DatasetError):
        databases.switch_database("main")
    assert not (Path(db.DATA_DIR) / databases.REGISTRY_NAME).exists()


# --- create / switch -----------------------------------------------------------------
def test_a_new_database_copies_preferences_and_settings_but_not_migration_markers(ds):
    _add(ds, "1 Old Street")
    e = databases.create_database("Working · from Oct 2026")
    path = Path(db.DATA_DIR) / e["file"]
    s = _settings(path)
    assert s["budget_max"] == 2000 and s["last_sync_id"] == 777            # copied (R7)
    assert "g16_unit_identity" not in s                                      # main's own history
    assert _count(path, "SELECT COUNT(*) FROM preferences") == len(default_preferences())
    assert _count(path) == 0                                                 # no listings
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()     # not switched
    assert _count(path, "SELECT COUNT(*) FROM decision_log WHERE event_type = 'dataset'") == 1
    assert _count(config.DB_PATH, "SELECT COUNT(*) FROM decision_log WHERE event_type = 'dataset'") == 1


def test_a_switch_moves_everything_and_a_capture_lands_only_in_the_active_database(ds):
    _add(ds, "1 Old Street")
    e = databases.create_database("Working", make_active=True)
    new = Path(db.DATA_DIR) / e["file"]
    from nest.web.app import app
    with TestClient(app) as c:
        r = c.post("/capture", json={"url": "https://streeteasy.com/for-rent/bayonne", "title": "s",
                                     "kind": "search", "html": SEARCH})
        assert r.status_code == 200 and r.json()["database"] == "Working"     # R3: named
        home = c.get("/", headers=HTML).text
        assert "77 New Street" in home and "1 Old Street" not in home
        assert "Dataset" in home and "Working" in home                        # R6: the chip
    assert _count(new) == 1 and _count(config.DB_PATH) == 1                   # isolated
    databases.switch_database("main")
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()
    assert [l.address for l in Repository().list_listings()] == ["1 Old Street"]


def test_every_switch_is_logged_in_both_databases(ds):
    e = databases.create_database("Working")
    databases.switch_database(e["id"], actor="a visitor")
    new = Path(db.DATA_DIR) / e["file"]
    for path in (new, config.DB_PATH):
        c = sqlite3.connect(path)
        rows = [r[0] for r in c.execute("SELECT summary FROM decision_log WHERE event_type = 'dataset'")]
        c.close()
        assert any("switched by a visitor" in s and "'Main' -> 'Working'" in s for s in rows)


def test_a_request_keeps_its_database_across_a_switch(ds):
    e = databases.create_database("Working")
    main = db.active_path()
    with db.pinned(main):
        databases.switch_database(e["id"])
        assert db.active_path() == main                                      # pinned
        conn = db.connect()
        try:
            assert Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve() == main.resolve()
        finally:
            conn.close()
    assert db.active_path().resolve() == (Path(db.DATA_DIR) / e["file"]).resolve()


def test_a_background_job_keeps_the_database_it_started_on(ds):
    from nest.vision import jobs
    e = databases.create_database("Working")
    started, go, seen = threading.Event(), threading.Event(), {}

    def run(cancel, bump):
        started.set()
        go.wait(5)
        seen["path"] = db.active_path()

    main = db.active_path()
    ok, _ = jobs.start("test", "pin", 1, run)
    assert ok and started.wait(5)
    data = databases.ensure_registry()
    data["active"] = e["id"]                       # the registry moves under the running job
    databases._save(data)
    go.set()
    for _ in range(100):
        if not jobs.running():
            break
        threading.Event().wait(0.05)
    assert seen["path"] == main


def test_a_switch_is_refused_while_a_vision_job_runs(ds, monkeypatch):
    from nest.vision import jobs
    e = databases.create_database("Working")
    monkeypatch.setattr(jobs, "running", lambda: True)
    with pytest.raises(databases.DatasetError, match="vision job"):
        databases.switch_database(e["id"])
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()


def test_a_switched_to_database_is_brought_up_to_date_with_its_own_backup(ds):
    e = databases.create_database("Working")
    path = Path(db.DATA_DIR) / e["file"]
    with db.pinned(path):
        _add(Repository(), "5 Pine Street")                                  # listings, no G16 marker
    databases.switch_database(e["id"])
    assert "g16_unit_identity" in _settings(path)                            # migrated on switch
    backups = sorted(p.name for p in (Path(db.DATA_DIR) / "backups").glob("*.db"))
    assert any(n.startswith(f"nest.pre-{e['id']}-g16-") for n in backups)    # named by dataset


# --- archive, rename, labels, no delete ------------------------------------------------
def test_archive_and_start_new_keeps_everything(ds):
    for i in range(3):
        _add(ds, f"{i} Old Street")
    out = databases.archive_and_start_new("Archive · Jul–Oct 2026", "Working · from Oct 2026")
    assert databases.current_label() == "Working · from Oct 2026"
    assert _count(config.DB_PATH) == 3                                       # untouched
    assert Path(out["backup"]["path"]).exists()
    labels = {d["id"]: d["label"] for d in databases.listing()["databases"]}
    assert labels["main"] == "Archive · Jul–Oct 2026"
    assert _settings(Path(db.DATA_DIR) / out["new"]["file"])["budget_max"] == 2000
    # the roles swap at will (R4): switch back, rename both
    databases.switch_database("main")
    databases.rename_database("main", "Working again")
    assert databases.current_label() == "Working again"


def test_names_are_checked_and_never_collide(ds):
    databases.create_database("Working")
    with pytest.raises(databases.DatasetError):
        databases.create_database("working")                                 # case-insensitive
    with pytest.raises(databases.DatasetError):
        databases.create_database("   ")
    with pytest.raises(databases.DatasetError):
        databases.rename_database("main", "Working")
    with pytest.raises(databases.DatasetError):
        databases.create_database("x" * 61)


def test_there_is_no_way_to_delete_a_dataset():
    from nest.web.app import app
    paths = {(m, r.path) for r in app.routes for m in getattr(r, "methods", ()) if "/databases" in r.path}
    assert all(m in ("GET", "POST", "HEAD") for m, _ in paths)
    assert not any("delete" in p or "remove" in p for _, p in paths)
    assert not [n for n in dir(databases) if "delete" in n.lower() or "remove" in n.lower()]


# --- a broken registry --------------------------------------------------------------------
def test_an_unreadable_registry_falls_back_and_is_never_overwritten(ds):
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    reg.write_text("{ not json", encoding="utf-8")
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()
    assert "could not be read" in databases.problem()
    with pytest.raises(databases.DatasetError):
        databases.create_database("Working")
    assert reg.read_text(encoding="utf-8") == "{ not json"
    from nest.web.app import app
    with TestClient(app) as c:
        page = c.get("/", headers=HTML).text
    assert "Dataset registry" in page


def test_a_registry_cannot_point_outside_the_data_folder(ds):
    reg = Path(db.DATA_DIR) / databases.REGISTRY_NAME
    reg.write_text(json.dumps({"version": 1, "active": "evil", "databases": [
        {"id": "evil", "label": "Evil", "file": "../evil.db"}]}), encoding="utf-8")
    assert databases.problem() and db.active_path().resolve() == Path(config.DB_PATH).resolve()


def test_a_missing_active_file_falls_back_with_a_warning(ds):
    e = databases.create_database("Working", make_active=True)
    (Path(db.DATA_DIR) / e["file"]).rename(Path(db.DATA_DIR) / "moved-away.db")
    assert db.active_path().resolve() == Path(config.DB_PATH).resolve()
    assert "missing" in databases.problem()
    with pytest.raises(databases.DatasetError, match="missing"):
        databases.switch_database(e["id"])
    (Path(db.DATA_DIR) / "moved-away.db").unlink()


# --- the pages and who may act ----------------------------------------------------------------
def test_the_datasets_page_and_actions_render(ds):
    from nest.web.app import app
    with TestClient(app) as c:
        page = c.get("/preferences/databases", headers=HTML)
        assert page.status_code == 200 and "Archive and start new" in page.text
        r = c.post("/preferences/databases/archive", data={"archive_label": "Archive A",
                                                         "new_label": "Working B"}, follow_redirects=False)
        assert r.status_code == 303 and "f=" in r.headers["location"]
        page = c.get(r.headers["location"], headers=HTML).text
        assert "Archived as" in page and "Working B" in page
        assert "Archived as" not in c.get(r.headers["location"], headers=HTML).text   # one-shot
        assert c.get("/develop/costs", headers=HTML).status_code == 200
        assert "Pulling into the active dataset" in c.get("/develop/sync", headers=HTML).text


def test_alyssa_can_switch_but_only_the_maker_creates_renames_or_archives(ds, monkeypatch):
    e = databases.create_database("Working")
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "s3cret-token-value-0123456789")
    from nest.web.app import app
    with TestClient(app) as c:
        assert c.get("/preferences/databases", headers=HTML).status_code == 200
        r = c.post("/preferences/databases/switch", data={"id": e["id"]}, follow_redirects=False)
        assert r.status_code == 303 and "Now using" in c.get(r.headers["location"], headers=HTML).text
        assert databases.current_label() == "Working"
        for path, data in (("/preferences/databases/new", {"label": "X"}),
                           ("/preferences/databases/rename", {"id": "main", "label": "Y"}),
                           ("/preferences/databases/archive", {"archive_label": "A", "new_label": "B"})):
            assert c.post(path, data=data, follow_redirects=False).status_code == 401
        x = c.post("/preferences/databases/switch", data={"id": "main"},
                   headers={"sec-fetch-site": "cross-site"}, follow_redirects=False)
        assert x.status_code == 403                                          # a forged form
    assert databases.current_label() == "Working"


def test_the_bookmarklet_and_import_name_the_dataset():
    from nest.web.app import build_bookmarklet
    assert "j.database" in build_bookmarklet("http://127.0.0.1:8964/capture")
    ext = Path(__file__).resolve().parents[1] / "extension"
    assert json.loads((ext / "manifest.json").read_text(encoding="utf-8"))["version"] == "1.3.0"
    assert "resp.database" in (ext / "content.js").read_text(encoding="utf-8")
