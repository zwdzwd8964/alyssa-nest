"""Test setup: force all storage into a throwaway temp directory before ``nest``
is imported, so tests never touch Alyssa's real data.

G15.3 (test isolation): this used to be ``os.environ.setdefault("NEST_DATA_DIR", ...)``,
which silently KEPT a real ``NEST_DATA_DIR`` / ``NEST_DB_PATH`` from the shell (Railway, a
sourced ``.env``) — and the ``repo`` fixture then ``unlink()``-ed that REAL database. Now the
two storage paths are always ASSIGNED to a fresh temp dir, every other ``NEST_*`` variable
(API keys, SMTP, access tokens, ...) is dropped so the suite is hermetic and never reads a
machine secret, and a fixture refuses to delete any database outside that temp dir.
"""
import os
import shutil
import tempfile
from pathlib import Path

# --- hermetic environment: MUST run before anything imports ``nest`` ----------------------
TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="nest_test_")).resolve()
TEST_DB_PATH = TEST_DATA_DIR / "nest.db"
_OWNED_ENV = {"NEST_DATA_DIR", "NEST_DB_PATH"}
# Test-control switches (never a secret or a config value) that must reach the tests: G18's
# opt-out for the local gold set (tests/test_g18_gold.py, D22).
KEPT_ENV = {"NEST_SKIP_PRIVATE_GOLD"}

for _key in [k for k in os.environ if k.upper().startswith("NEST_")]:
    if _key.upper() not in _OWNED_ENV and _key.upper() not in KEPT_ENV:
        os.environ.pop(_key, None)          # no machine secret/config leaks into a test
os.environ["NEST_DATA_DIR"] = str(TEST_DATA_DIR)   # assignment, never setdefault
os.environ["NEST_DB_PATH"] = str(TEST_DB_PATH)

import pytest  # noqa: E402

from nest import config, db  # noqa: E402
from nest.repository import Repository  # noqa: E402


def is_test_path(path) -> bool:
    """True only for a path inside the throwaway dir this conftest created."""
    try:
        Path(path).resolve().relative_to(TEST_DATA_DIR)
        return True
    except ValueError:
        return False


# Belt-and-braces: if ``nest`` was somehow imported BEFORE this file ran (a plugin, a
# ``-p`` import, a stray root conftest), its module-level paths still point at the real
# data. Abort the whole session rather than let any fixture's ``unlink()`` reach it.
for _name, _path in (("config.DATA_DIR", config.DATA_DIR), ("config.DB_PATH", config.DB_PATH),
                     ("db.DATA_DIR", db.DATA_DIR), ("db.DB_PATH", db.DB_PATH)):
    if not is_test_path(_path):
        raise pytest.UsageError(
            f"refusing to run tests: {_name}={_path} is outside the test temp dir {TEST_DATA_DIR} "
            "(nest was imported before tests/conftest.py could isolate it)")


def safe_unlink_db(path=None):
    """Delete the test database — refusing (loudly) any path outside the conftest temp dir."""
    path = Path(path or config.DB_PATH)
    if not is_test_path(path):
        raise RuntimeError(f"refusing to delete {path}: not inside the test temp dir {TEST_DATA_DIR}")
    if path.exists():
        path.unlink()


# G18: a live capture never starts the background note job in a test (no thread, no LLM); job
# tests call ``note_jobs.run_once`` / ``run`` themselves, or turn AUTO_START on with monkeypatch.
from nest.enrichment import note_jobs  # noqa: E402

note_jobs.AUTO_START = False

# Tidy: no scheduler thread in a test (the app's lifespan would start one); tests call
# ``tidy.sweep`` / ``tidy.tick`` themselves.
from nest import tidy  # noqa: E402

tidy.AUTO_START = False


@pytest.fixture(autouse=True)
def _no_note_job_left_running():
    """Stop and join any note job a test started, so none outlives it (or writes into the next
    test's database)."""
    yield
    note_jobs.reset(timeout=15)


@pytest.fixture
def repo():
    """A Repository backed by a fresh, empty database for each test."""
    safe_unlink_db(config.DB_PATH)
    return Repository()


def pytest_sessionfinish(session, exitstatus):
    """Remove this session's throwaway data dir — its DB and the G15.3 safety backups the app
    lifespan takes on each fresh start — so runs don't pile up copies in the system temp dir.
    Only ever the directory this conftest created."""
    if TEST_DATA_DIR.name.startswith("nest_test_") and is_test_path(TEST_DATA_DIR):
        shutil.rmtree(TEST_DATA_DIR, ignore_errors=True)
