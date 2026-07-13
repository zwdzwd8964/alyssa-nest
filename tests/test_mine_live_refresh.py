"""The mine must keep up with the Human, who captures NEW listings WHILE it runs.

``mine_library`` used to snapshot its listing list ONCE, before the loop — so a listing captured
mid-run was silently missed for the whole run (hours). It now RE-QUERIES the list at the top of every
pass and stops when a full pass makes zero api calls.

The termination test is the subtle part, and the second test pins it: it must key on "this pass made
NO api calls", NEVER on "some photo still lacks an analyzed row" — the cap-K prefilter permanently
drops the photos beyond K, and those never get an analyzed row, so a pending-photo condition could
never reach zero and the miner would spin forever, re-walking the library at 100% CPU.
"""
from nest import db, services
from nest.models import Listing
from nest.vision import engines as vengines

ENGINE, MODEL = "vision_ledger_v1", "gpt-5-mini"


def _capture(repo, addr, n=2):
    """Simulate a capture: a listing whose gallery rows are CDN-only (no local file), like the real
    browser-extension capture path."""
    l = Listing(address=addr, rent=2000)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    conn = db.connect()
    for i in range(n):
        conn.execute(
            "INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
            "download_status, position, created_at) VALUES (?,?,?,?,?,?,?)",
            (l.id, "https://photos.zillowstatic.com/fp/%d-%d.webp" % (l.id, i),
             "gallery", None, "pending", i, "2026-07-13T00:00:00"))
    conn.commit()
    conn.close()
    return l.id


def test_mine_picks_up_a_listing_captured_mid_run(repo, monkeypatch):
    """The snapshot bug: a listing captured while the mine walks must be analyzed, not missed."""
    a = _capture(repo, "1 First Street")
    visited, state = [], {"captured": False, "seen": set()}

    def fake_analyze(_repo, lid, **kw):
        visited.append(lid)
        first_time = lid not in state["seen"]
        state["seen"].add(lid)
        if not state["captured"]:                 # a capture lands WHILE the mine is walking
            state["captured"] = True
            _capture(repo, "2 Captured Mid Run")
        assert len(visited) < 40, "drain loop failed to terminate"
        return {"calls_made": 1 if first_time else 0}

    monkeypatch.setattr(vengines, "analyze_listing", fake_analyze)
    vengines.mine_library(repo, ENGINE, MODEL, k=8)

    conn = db.connect()
    ids = {r[0] for r in conn.execute("SELECT id FROM listings")}
    conn.close()
    b = (ids - {a}).pop()
    assert a in visited
    assert b in visited, "a listing captured MID-RUN must be picked up (this was the snapshot bug)"


def test_mine_terminates_even_though_capK_leaves_photos_unanalyzed(repo, monkeypatch):
    """20 photos with K=8 -> 12 are dropped forever and NEVER get an analyzed row. Stopping on
    'pending photos' would loop forever; stopping on 'no api calls this pass' terminates."""
    _capture(repo, "3 Capped Avenue", n=20)
    calls = {"n": 0}

    def fake_analyze(_repo, lid, **kw):
        calls["n"] += 1
        assert calls["n"] < 30, "mine_library did not terminate — infinite loop"
        return {"calls_made": 0}                  # everything cached; nothing new to do

    monkeypatch.setattr(vengines, "analyze_listing", fake_analyze)
    done = vengines.mine_library(repo, ENGINE, MODEL, k=8)
    assert done == 1 and calls["n"] == 1, "a zero-call pass must end the run immediately"


def test_mine_rebaselines_the_progress_bar_each_pass(repo, monkeypatch):
    """Progress is PER-PASS. Without this, pass 2 re-bumps every cached photo and the bar blows
    past 100%."""
    _capture(repo, "4 Bar Street", n=3)
    totals, seen = [], set()

    def fake_analyze(_repo, lid, **kw):
        first = lid not in seen
        seen.add(lid)
        return {"calls_made": 1 if first else 0}

    monkeypatch.setattr(vengines, "analyze_listing", fake_analyze)
    vengines.mine_library(repo, ENGINE, MODEL, k=8, new_pass=lambda t: totals.append(t))
    # pass 1 does the work, pass 2 finds nothing new -> 2 passes, each re-baselined to the survivors
    assert totals == [3, 3]


def test_mine_stops_immediately_on_cancel(repo, monkeypatch):
    """Cancel must break out of the OUTER loop too, not just the inner listing walk."""
    import threading

    _capture(repo, "5 Stop Street")
    cancel = threading.Event()

    def fake_analyze(_repo, lid, **kw):
        cancel.set()                              # the Human hits Stop during the first listing
        return {"calls_made": 1}                  # would otherwise trigger another pass forever

    monkeypatch.setattr(vengines, "analyze_listing", fake_analyze)
    done = vengines.mine_library(repo, ENGINE, MODEL, k=8, cancel=cancel)
    assert done == 1
