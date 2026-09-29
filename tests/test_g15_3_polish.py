"""G15.3 polish — test isolation.

Load-bearing: the suite can never reach a real database or a machine secret. ``conftest``
ASSIGNS the storage paths to its own temp dir (not ``setdefault``), drops every other
``NEST_*`` env var, and refuses to delete any DB outside that dir — proven in a subprocess
that starts from a hostile environment (real-looking ``NEST_DB_PATH`` sentinel + a routing key).
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import conftest
from nest import config, db
from nest.sources import routing

ROOT = Path(__file__).resolve().parents[1]


# --- 1) test isolation ---------------------------------------------------------------
def test_storage_paths_live_in_the_conftest_temp_dir():
    tmp = conftest.TEST_DATA_DIR
    assert config.DATA_DIR.resolve() == tmp
    assert config.DB_PATH.resolve() == tmp / "nest.db"
    assert db.DB_PATH.resolve() == tmp / "nest.db"          # db.py binds the path at import
    assert conftest.is_test_path(config.DB_PATH)
    assert os.environ["NEST_DATA_DIR"] == str(tmp)
    assert os.environ["NEST_DB_PATH"] == str(tmp / "nest.db")


def test_no_nest_secret_or_config_leaks_into_the_suite():
    leaked = sorted(k for k in os.environ
                    if k.upper().startswith("NEST_") and k.upper() not in {"NEST_DATA_DIR", "NEST_DB_PATH"})
    assert leaked == []
    for name in ("gmaps_routing_key", "gmaps_browser_key", "openai_api_key", "rentcast_api_key",
                 "brave_api_key", "smtp_host", "smtp_user", "smtp_pass", "access_token", "hub_token"):
        assert config.get_secret(name) is None, name
    assert routing.get_provider({}).name == "null"          # the old env-dependent failure


def test_safe_unlink_refuses_a_db_outside_the_temp_dir(tmp_path):
    sentinel = tmp_path / "nest.db"                         # pytest's tmp_path is NOT conftest's dir
    sentinel.write_bytes(b"real data")
    with pytest.raises(RuntimeError, match="refusing to delete"):
        conftest.safe_unlink_db(sentinel)
    assert sentinel.read_bytes() == b"real data"


def test_repo_fixture_gives_a_fresh_db_inside_the_temp_dir(repo):
    assert repo.list_listings() == []
    assert conftest.is_test_path(config.DB_PATH) and config.DB_PATH.exists()


def test_conftest_overrides_a_hostile_environment_in_a_fresh_process(tmp_path):
    """Import conftest the way pytest does, but from an env that points NEST_DB_PATH at a
    'real' DB and carries a routing key: the paths must be reassigned, the key dropped, and
    the fixture's delete must never reach the sentinel."""
    real_dir = tmp_path / "real_data"
    real_dir.mkdir()
    sentinel = real_dir / "nest.db"
    sentinel.write_bytes(b"alyssa's real listings")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("NEST_")}
    env.update({"NEST_DATA_DIR": str(real_dir), "NEST_DB_PATH": str(sentinel),
                "NEST_GMAPS_ROUTING_KEY": "dummy", "NEST_OPENAI_API_KEY": "dummy"})
    code = (
        "import os, sys; sys.path.insert(0, 'tests'); import conftest; "
        "from nest import config; "
        "conftest.safe_unlink_db(); "
        "print(config.DB_PATH); "
        "print(sorted(k for k in os.environ if k.upper().startswith('NEST_')))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    db_line, env_line = out.stdout.strip().splitlines()[-2:]
    assert Path(db_line).resolve() != sentinel.resolve()
    assert "nest_test_" in db_line
    assert env_line == "['NEST_DATA_DIR', 'NEST_DB_PATH']"
    assert sentinel.read_bytes() == b"alyssa's real listings"   # the "real" DB survived
