"""G7 — views & visual polish: the honesty-load-bearing behaviors.

The empty-input 422 killed; pagination totals/order honest (blocked-last GLOBAL, folded
counts, filters carried across pages); the mixed feedback form (kind='mixed', no
migration) + an honest, append-only shipped loop; and a compare best-in-row that marks
unknowns and never lets a blank silently win or lose.
"""
import math

import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository
from nest.web.app import PER_PAGE, _cmp_cat_win, _cmp_win


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def _add(repo, addr, rent, **kw):
    l = Listing(address=addr, rent=rent, **kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


def _blocked(repo, addr, rent):
    # a deal-breaker (5th-floor walk-up) -> score.blocked True
    return _add(repo, addr, rent, floor=6, walkup_or_elevator="walkup",
                attributes={"has_bedroom_window": True})


# --- T2: the empty-input 422 bug + tri-state safety -------------------------
def test_all_blank_filter_submit_is_200_not_422(client):
    r = client.get("/?price_min=&price_max=&beds_min=&beds_max=&max_deposit=&q=")
    assert r.status_code == 200                       # was a 422 before the fix


def test_map_and_api_blank_numeric_filters_are_200(client):
    assert client.get("/map?price_min=&beds_min=&max_deposit=").status_code == 200
    assert client.get("/api/map-data?price_min=&max_deposit=").status_code == 200


def test_filled_numeric_filter_still_works(client):
    r = Repository()
    _add(r, "cheapplace", 2000, is_no_fee=True)
    _add(r, "priceyplace", 5000, is_no_fee=True)
    html = client.get("/?price_max=2500").text
    assert "cheapplace" in html and "priceyplace" not in html


# --- T1: numbered pagination, honest totals + GLOBAL blocked-last -----------
def test_pagination_math_and_filter_carry(client):
    r = Repository()
    for i in range(40):
        _add(r, f"place{i:02d}", 2000 + i, is_no_fee=True)
    pages = math.ceil(40 / PER_PAGE)
    assert f"page 1 of {pages}" in client.get("/").text
    p2 = client.get("/?sort=price_asc&status=all&page=2").text
    assert "sort=price_asc" in p2 and "status=all" in p2 and "page=1" in p2   # prev keeps filters


def test_blocked_last_is_global_not_per_page(client):
    r = Repository()
    for i in range(20):
        _add(r, f"ok{i:02d}", 2500, is_no_fee=True)
    _blocked(r, "DEALBREAKER", 1500)
    last = math.ceil(21 / PER_PAGE)
    assert "DEALBREAKER" not in client.get("/?page=1").text          # not sliced onto page 1...
    assert "DEALBREAKER" in client.get(f"/?page={last}").text        # ...it lands last, globally


def test_recent_sort_keeps_blocked_last(client):
    r = Repository()
    for i in range(5):
        _add(r, f"ok{i}", 2500, is_no_fee=True)
    _blocked(r, "RECENTBLOCK", 1500)                                 # newest AND blocked
    h = client.get("/?sort=recent").text
    # despite being newest, the blocked listing must appear AFTER the normal ones.
    assert h.index("RECENTBLOCK") > h.index("ok4")


# --- T4: mixed feedback form + honest, append-only shipped loop -------------
def test_mixed_form_stores_kind_and_payload_no_migration(client):
    client.post("/suggestions", data={"rating": "4", "tags": ["design", "bug"], "body": "nice"},
                headers={"hx-request": "true"})
    s = Repository().list_suggestions()[0]
    assert s.kind == "mixed" and s.payload.get("rating") == 4
    assert set(s.payload.get("tags")) == {"design", "bug"} and s.body == "nice"


def test_rating_only_accepted_but_empty_rejected(client):
    ok = client.post("/suggestions", data={"rating": "5", "from_path": "/"}, headers={"hx-request": "true"})
    assert "Sent to the maker" in ok.text and "rating 5/5" in ok.text
    bad = client.post("/suggestions", data={"from_path": "/"}, headers={"hx-request": "true"})
    assert "before sending" in bad.text and Repository().count_suggestions() == 1


def test_shipped_loop_is_honest_and_append_only(client):
    client.post("/suggestions", data={"rating": "5"}, headers={"hx-request": "true"})
    sid = Repository().list_suggestions()[0].id
    assert "live now" not in client.get("/").text                   # not shipped -> no ribbon
    client.post(f"/develop/inbox/{sid}/ship", follow_redirects=False)
    assert "live now" in client.get("/").text                       # shipped -> ribbon
    client.post(f"/develop/inbox/{sid}/ack", follow_redirects=False)
    assert "live now" not in client.get("/").text                   # acked -> gone
    s = Repository().get_suggestion(sid)                            # append-only: nothing deleted
    assert s and s.payload.get("shipped_at") and s.payload.get("ack_seen")
    assert Repository().count_suggestions() == 1


def test_suggestion_never_touches_feedback_events(client):
    import sqlite3
    client.post("/suggestions", data={"rating": "3"}, headers={"hx-request": "true"})
    conn = sqlite3.connect(config.DB_PATH)
    n = conn.execute("SELECT COUNT(*) FROM feedback_events").fetchone()[0]
    conn.close()
    assert n == 0


# --- T5: compare best-in-row (known-only) + unknown never a silent winner ----
def test_cmp_win_helpers_need_a_real_distinction():
    assert _cmp_win([(0, 2500), (1, 3500)], "min") == {0}
    assert _cmp_win([(0, 2500), (1, 2500)], "min") == set()          # all equal -> no winner
    assert _cmp_win([(0, 2500)], "min") == set()                     # <2 known -> no winner
    assert _cmp_cat_win([0], 2) == {0}                               # 1 good of 2 -> winner
    assert _cmp_cat_win([0, 1], 2) == set()                          # all good -> no distinction


def test_compare_best_in_row_and_unknown_token(client):
    r = Repository()
    a = _add(r, "cheapA", 2500, is_no_fee=True, is_rent_stabilized=True, bedrooms=1)
    b = _add(r, "priceyB", 3500, bedrooms=2)                        # rent-stab + fee UNKNOWN
    t = client.get(f"/compare?ids={a}&ids={b}").text
    assert "lowest rent" in t and "most beds" in t                  # known-only winners marked
    assert "unknown" in t                                          # B's unknowns shown as unknown, never "no"
    assert "cmp-desktop" in t and "cmp-cards" in t                  # responsive: table + listing cards


def test_compare_single_listing_marks_no_winner(client):
    r = Repository()
    a = _add(r, "solo", 2500, is_no_fee=True)
    t = client.get(f"/compare?ids={a}").text
    assert "lowest rent" not in t and "▲" not in t             # no bogus winners on one listing
