"""G15.3 polish — test isolation + small honest-copy / UI fixes.

Load-bearing:
- the suite can never reach a real database or a machine secret: ``conftest`` ASSIGNS the
  storage paths to its own temp dir (not ``setdefault``), drops every other ``NEST_*`` env
  var, and refuses to delete any DB outside that dir — proven in a subprocess that starts
  from a hostile environment (real-looking ``NEST_DB_PATH`` sentinel + a routing key);
- the Data page renders an em dash, never a literal ``&mdash;``;
- the Top Picks fit-floor counter says what it counts ("fit under 55"), never "over budget";
- the post-reaction toast says what actually ran (only Like/Reject nudge weights; thin data
  may leave the order unchanged) instead of "updated the model and re-ranked everything";
- the phone-width nav rules (CSS-only) that keep each tier on one line.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import conftest
from nest import config, db, recommend, services
from nest.models import Listing
from nest.repository import Repository
from nest.seed import default_preferences
from nest.sources import routing

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client():
    """A TestClient on a fresh DB (the context manager fires the startup seed)."""
    conftest.safe_unlink_db()
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def _add(r, **kw):
    l = Listing(**kw)
    l.id = r.add_listing(l)
    services.score_and_store(r, l, log=False)
    return l.id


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
    # G19 Q19: NEST_SKIP_PRIVATE_GOLD is G18's test-control switch (conftest.KEPT_ENV), never a
    # secret or a config value, so a run with it set is not a leak. Nothing else may pass.
    allowed = {"NEST_DATA_DIR", "NEST_DB_PATH", "NEST_SKIP_PRIVATE_GOLD"}
    assert conftest.KEPT_ENV <= allowed                     # widening KEPT_ENV must widen this too
    leaked = sorted(k for k in os.environ
                    if k.upper().startswith("NEST_") and k.upper() not in allowed)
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
    # the child's own nest_test_* dir lands in pytest's managed tmp_path, not the system temp
    env.update({"TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)})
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


def test_conftest_aborts_when_nest_was_imported_first(tmp_path):
    """The session-abort guard: if nest is imported BEFORE conftest could isolate it (a plugin, a
    -p import), its paths point at the real data, so conftest must refuse to run at all — the one
    backstop for every fixture that deletes the DB."""
    real_dir = tmp_path / "real_data"
    real_dir.mkdir()
    sentinel = real_dir / "nest.db"
    sentinel.write_bytes(b"real")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("NEST_")}
    env.update({"NEST_DATA_DIR": str(real_dir), "NEST_DB_PATH": str(sentinel),
                "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)})
    code = "import sys; import nest.config; sys.path.insert(0, 'tests'); import conftest"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode != 0
    assert "refusing to run tests" in out.stderr
    assert sentinel.read_bytes() == b"real"


# --- 2) Data page: no literal HTML entity -------------------------------------------
def test_coverage_page_renders_an_em_dash_not_a_literal_entity(client):
    r = client.get("/develop/coverage")
    assert r.status_code == 200
    assert "the LLM brain — its #1 input" in r.text
    assert "&amp;mdash;" not in r.text
    assert re.search(r"&amp;[a-z]+;", r.text) is None       # no double-escaped entity anywhere


# --- 3) Top Picks: the fit-floor counter says what it counts -------------------------
def test_top_picks_counts_below_floor_under_an_honest_key(repo):
    for pref in default_preferences():
        repo.upsert_preference(pref)
    repo.set_setting("budget_max", 3000)
    _add(repo, address="over", rent=99999, tenant_broker_fee=0)          # shrunk fit ~30
    data = recommend.top_picks(repo, 12)
    assert data["excluded"]["below_floor"] == 1
    assert "over_budget" not in data["excluded"]
    assert data["floor"] == recommend.RECOMMEND_FLOOR


def test_top_picks_page_labels_the_floor_counter_as_fit_under(client):
    r = Repository()
    r.set_setting("budget_max", 3000)
    _add(r, address="over", rent=99999, tenant_broker_fee=0)
    page = client.get("/top-picks")
    assert page.status_code == 200
    assert "1 fit under 55</span>" in page.text
    assert "over budget ·" not in page.text                 # the old, inaccurate label
    assert "they are all still on Listings" in page.text    # not hidden: the tooltip says where


# --- 5) the post-reaction toast + hint say what actually ran -------------------------
def _weights(r):
    return {p.key: p.weight for p in r.list_preferences()}


def test_like_toast_is_honest_about_what_moved(client):
    r = Repository()
    lid = _add(r, address="1 Toast St", rent=2000, tenant_broker_fee=0)
    page = client.post(f"/listings/{lid}/feedback", data={"kind": "like"})
    assert page.status_code == 200
    assert "nudged any matching preference weights and re-scored" in page.text
    assert "the order often won" in page.text
    assert "re-ranked everything" not in page.text         # the old overclaim


def test_save_toast_does_not_claim_a_model_update(client):
    r = Repository()
    lid = _add(r, address="2 Toast St", rent=2000, tenant_broker_fee=0)
    before = _weights(r)
    page = client.post(f"/listings/{lid}/feedback", data={"kind": "save"})
    assert page.status_code == 200
    assert _weights(Repository()) == before                 # Save really moves no weight...
    assert "Save and Undecided just record your reaction" in page.text   # ...and the toast says so
    assert "nudged" not in page.text and "re-ranked everything" not in page.text


def test_feedback_hint_scopes_the_reason_nudge_to_like_and_reject(client):
    r = Repository()
    lid = _add(r, address="3 Hint St", rent=2000, tenant_broker_fee=0)
    page = client.get(f"/listings/{lid}")
    assert "With Like or Reject, naming one of your preferences" in page.text
    assert "name a feature and it weighs that more" not in page.text


# --- 4) phone-width nav: CSS-only, one line per tier ---------------------------------
def test_nav_pills_never_wrap_and_phone_groups_scroll_instead_of_wrapping():
    css = (ROOT / "nest" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    block = css[css.index("G15.3 — the narrow-width top nav"):]
    assert re.search(r"\.lens \.lensbtn, \.tier2 \.tab, \.compareact \{ white-space: nowrap; \}", block)
    narrow = block[block.index("@media (max-width: 720px)"):block.index("@media (max-width: 640px)")]
    assert "flex-wrap: nowrap" in narrow and "overflow-x: auto" in narrow and "min-width: 0" in narrow
    assert ".tellmaker .lbl { display: none; }" in narrow
    # the wordmark is hidden VISUALLY only on the narrowest phones (still read by screen readers)
    tiny = block[block.index("@media (max-width: 380px)"):]
    assert ".tier1 .brandname" in tiny and "display: none" not in tiny
