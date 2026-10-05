"""G15.3 follow-up — a safety copy of the live DB before the one-time migration changes it.

Guarantees:
- Before the migration first changes anything (no marker yet, listings present), a consistent
  SQLite-backup-API copy is written to <DATA_DIR>/backups/nest.pre-g15.3-<UTC stamp>.db. It holds
  the same listings in their PRE-migration state, and its path + size are recorded in the
  migration's decision_log entry. An empty DB is not backed up; once the marker is set no backup
  is ever taken again.
- If the backup fails for ANY reason the migration is DEFERRED: nothing changes, the failure is
  logged, the app still starts, and the next start retries. A half-written copy is removed, and a
  volume too full to keep headroom for the live DB is refused before anything is written.
"""
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nest import config, db, services
from nest import data_foundation as df
from nest.models import Listing
from nest.seed import default_preferences

HTML = {"accept": "text/html,application/xhtml+xml"}
BACKUP_NAME = re.compile(r"^nest\.pre-g15\.3-\d{8}-\d{6}(-\d+)?\.db$")


def _add(repo, address, rent=None, score=True, **kw):
    l = Listing(address=address, rent=rent, **kw)
    l.id = repo.add_listing(l)
    if score:
        services.score_and_store(repo, l, log=False)
    return l.id


def _backups(root):
    # G16 writes its own pre-migration copy (nest.pre-g16-*); these tests count G15.3's.
    d = Path(root) / "backups"
    return sorted(p for p in d.glob("*.db") if BACKUP_NAME.match(p.name)) if d.exists() else []


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Point config.DATA_DIR (where backups land) at a per-test dir; the DB stays put."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path


def _seed_pre_migration(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)
    ids = [_add(repo, f"{n} Backup Street", 2500, attributes={"amenities": ["elevator"]})
           for n in (1, 2, 3)]
    return ids


def _migration_logs(repo):
    return [d for d in repo.list_decisions() if d.event_type == "migration" and "G15.3" in d.summary]


# ---------------------------------------------------------------------------
# 1 · the pre-migration safety backup
# ---------------------------------------------------------------------------
def test_first_start_backs_up_the_pre_migration_db(repo, data_dir):
    ids = _seed_pre_migration(repo)
    rep = services.run_g15_3_startup(repo)

    files = _backups(data_dir)
    assert len(files) == 1 and BACKUP_NAME.match(files[0].name), files
    assert rep["backup"]["path"] == str(files[0]) and rep["backup"]["bytes"] == files[0].stat().st_size

    # a valid SQLite DB with the same listings, captured BEFORE the migration changed them
    bk = sqlite3.connect(str(files[0]))
    try:
        assert bk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert bk.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == len(ids) == repo.count_listings()
        assert bk.execute("SELECT COUNT(*) FROM listings WHERE walkup_or_elevator = 'elevator'").fetchone()[0] == 0
        assert bk.execute("SELECT 1 FROM settings WHERE key = ?", (df.G15_3_MARKER,)).fetchone() is None
    finally:
        bk.close()
    assert all(repo.get_listing(i).walkup_or_elevator == "elevator" for i in ids)   # the live DB migrated

    # the migration's own decision_log entry names the copy and its size (I5/I6)
    logs = _migration_logs(repo)
    assert len(logs) == 1
    assert logs[0].payload["backup"]["path"] == str(files[0])
    assert logs[0].payload["backup"]["bytes"] == files[0].stat().st_size
    assert logs[0].payload["backup"]["listings"] == len(ids)
    assert str(files[0]) in logs[0].summary and "Safety backup" in logs[0].summary


def test_second_start_makes_no_new_backup(repo, data_dir):
    _seed_pre_migration(repo)
    from nest.web.app import app
    with TestClient(app):
        pass
    assert len(_backups(data_dir)) == 1
    with TestClient(app):
        pass
    assert "backup" not in services.run_g15_3_startup(repo)
    assert len(_backups(data_dir)) == 1                                   # the marker gates it for good


def test_an_empty_db_is_not_backed_up(repo, data_dir):
    rep = services.run_g15_3_startup(repo)
    assert rep["gated"] is False and "backup" not in rep
    assert _backups(data_dir) == []
    assert df.G15_3_MARKER in repo.get_settings()


def test_a_failed_backup_defers_the_migration_and_the_app_still_starts(repo, data_dir, monkeypatch):
    ids = _seed_pre_migration(repo)
    real = services.backup_database

    def boom(conn, label):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(services, "backup_database", boom)
    from nest.web.app import app
    with TestClient(app) as c:                                            # startup completed
        assert c.get("/", headers=HTML).status_code == 200
    settings = repo.get_settings()
    assert df.G15_3_MARKER not in settings and not settings.get(df.G15_3_RESCORE_PENDING)
    assert all(repo.get_listing(i).walkup_or_elevator in (None, "", "unknown") for i in ids)   # untouched
    deferred = [d for d in repo.list_decisions() if d.event_type == "migration"
                and "DEFERRED" in d.summary and d.summary.startswith("G15.3")]
    assert len(deferred) == 1 and deferred[0].payload["stage"] == "backup"
    assert "No space left" in deferred[0].payload["error"]
    assert _backups(data_dir) == []

    # the next start retries: backup first, then the migration
    monkeypatch.setattr(services, "backup_database", real)
    rep = services.run_g15_3_startup(repo)
    assert rep["backup"] and len(_backups(data_dir)) == 1
    assert all(repo.get_listing(i).walkup_or_elevator == "elevator" for i in ids)


def test_a_too_full_volume_is_refused_before_writing(repo, data_dir, monkeypatch):
    _seed_pre_migration(repo)
    import shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**9, 10**9 - 1024, 1024))
    rep = services.run_g15_3_startup(repo)
    assert rep["deferred"] is True and "not enough free space" in rep["error"]
    assert _backups(data_dir) == [] and df.G15_3_MARKER not in repo.get_settings()


def test_a_half_written_backup_is_removed(repo, data_dir):
    _seed_pre_migration(repo)

    class Failing:
        """The real connection, except the copy dies half-way (after writing a table)."""
        def __init__(self, real):
            self.real = real

        def execute(self, *a):
            return self.real.execute(*a)

        def backup(self, target):
            target.execute("CREATE TABLE partial (x)")
            target.commit()
            raise sqlite3.OperationalError("disk I/O error")

    conn = db.connect()
    try:
        with pytest.raises(sqlite3.OperationalError):
            services.backup_database(Failing(conn), "g15.3")
    finally:
        conn.close()
    assert _backups(data_dir) == []




def _fake_free(monkeypatch, free):
    import shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**12, 0, free))


def _db_bytes():
    conn = db.connect()
    try:
        return (int(conn.execute("PRAGMA page_size").fetchone()[0])
                * int(conn.execute("PRAGMA page_count").fetchone()[0]))
    finally:
        conn.close()


def test_the_free_space_reserve_boundary(repo, data_dir, monkeypatch):
    """Room for the copy is not enough: max(DB size, 32 MiB) must REMAIN after it, so a migration
    that keeps failing can never fill the volume with retry copies."""
    _seed_pre_migration(repo)
    exp = _db_bytes()
    reserve = max(exp, services.BACKUP_MIN_RESERVE)
    _fake_free(monkeypatch, exp + reserve - 1)                 # the copy fits; the reserve does not
    rep = services.run_g15_3_startup(repo)
    assert rep["deferred"] is True and _backups(data_dir) == []
    assert df.G15_3_MARKER not in repo.get_settings()
    _fake_free(monkeypatch, exp + reserve)                     # exactly enough
    rep = services.run_g15_3_startup(repo)
    assert "deferred" not in rep and rep["backup"] and len(_backups(data_dir)) == 1


def test_the_reserve_grows_with_the_database(repo, data_dir, monkeypatch):
    _seed_pre_migration(repo)
    monkeypatch.setattr(services, "BACKUP_MIN_RESERVE", 1)    # so the DB-size side of max() decides
    exp = _db_bytes()
    _fake_free(monkeypatch, 2 * exp - 1)
    assert services.run_g15_3_startup(repo)["deferred"] is True
    assert _backups(data_dir) == []


def test_a_copy_that_does_not_hold_every_listing_is_refused_and_removed(repo, data_dir):
    _seed_pre_migration(repo)

    class Lossy:
        """The real connection, except the copy silently loses the listings."""
        def __init__(self, real):
            self.real = real

        def execute(self, *a):
            return self.real.execute(*a)

        def backup(self, target):
            self.real.backup(target)
            target.execute("DELETE FROM listings")
            target.commit()

    conn = db.connect()
    try:
        with pytest.raises(Exception, match="mismatch"):
            services.backup_database(Lossy(conn), "g15.3")
    finally:
        conn.close()
    assert _backups(data_dir) == []
