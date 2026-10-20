"""Tidy — duplicates and off-market listings, swept on a schedule (the Human's 2026-10-20 decisions).

Load-bearing guarantees:
- StreetEasy's own history saying a listing left the market moves it to the Off market shelf by
  itself; a search sighting after Nest learned that keeps it listed, and brings back one the sweep
  moved. A newer history event that is not off-market brings it back too.
- An apartment listed again (a newer listing of it, never on the market together with the older one)
  shelves the older listing by itself, unless the older one holds something the newer lacks (a known
  fact, photos, a description) or the two disagree. Two ads live together (a cross-post) stay one
  folded card and never go to the shelf (D8).
- A person's put-back, keep or undo holds against every rule until new evidence appears.
- A listing Alyssa reacted to (liked, saved, undecided) never moves by itself: it is a proposal.
- Nothing is deleted (I6): a move is a status change plus a decision_log row; restore, keep and
  undo are recorded, and the same evidence never asks again after a person said no.
- The schedule: after each Harvest run ends, and once a day; only local reads.
- The pages: the review page and the shelf are open; every action is the maker's (locked).
"""
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from nest import config, harvest, services, tidy
from nest.models import Listing, utcnow_iso

T0 = "2026-10-10T12:00:00+00:00"
OLD = "2026-09-20T12:00:00+00:00"     # an older listing last seen before the newer one appeared
LEARNED = "2026-10-15T12:00:00+00:00"


# --------------------------------------------------------------------------- #
#  Seeding helpers                                                              #
# --------------------------------------------------------------------------- #
def _unit(repo, slug, number="2"):
    with closing(repo._conn()) as conn:
        now = utcnow_iso()
        bid = conn.execute("INSERT INTO buildings (slug, address, created_at, updated_at) VALUES (?,?,?,?)",
                           (slug, slug.replace("-", " "), now, now)).lastrowid
        uid = conn.execute("INSERT INTO units (building_id, unit_number, created_at) VALUES (?,?,?)",
                           (bid, number, now)).lastrowid
        conn.commit()
    return int(uid)


def _add(repo, se, unit_id, address, status="active", rent=1900, seen=T0, notes="", attributes=None, url=None):
    l = Listing(address=address, bedrooms=1, rent=rent, neighborhood="Bayonne", source="streeteasy",
                url=url or f"https://streeteasy.com/rental/{se}", status=status, notes=notes,
                attributes=attributes or {})
    l.id = repo.add_listing(l)
    with closing(repo._conn()) as conn:
        conn.execute("UPDATE listings SET se_listing_id = ?, unit_id = ?, first_seen_at = ?, last_seen_at = ? "
                     "WHERE id = ?", (str(se) if se else None, unit_id, seen, seen, l.id))
        conn.commit()
    services.score_and_store(repo, repo.get_listing(l.id), log=False)
    return l.id


def _event(repo, unit_id, se, date, kind, learned=LEARNED):
    with closing(repo._conn()) as conn:
        conn.execute("INSERT INTO property_history (unit_id, event_date, event_type, price, source_listing_ref, "
                     "created_at) VALUES (?,?,?,?,?,?)", (unit_id, date, kind, 1900, str(se), learned))
        conn.commit()


def _seen_in_search(repo, lid, at):
    with closing(repo._conn()) as conn:
        conn.execute("INSERT INTO listing_observations (listing_id, captured_at, page_kind, rent, fields_json, "
                     "created_at) VALUES (?,?,?,?,?,?)", (lid, at, "search", 1900, "{}", at))
        conn.commit()


def _photos(repo, lid, n):
    with closing(repo._conn()) as conn:
        for i in range(n):
            conn.execute("INSERT INTO listing_media (listing_id, source_url, variant, position, created_at) "
                         "VALUES (?,?,?,?,?)", (lid, f"https://photos.example/{lid}/{i}.jpg", "gallery", i, utcnow_iso()))
        conn.commit()


def _rented(repo, se=5100, slug="1-oak-st-bayonne", status="active"):
    uid = _unit(repo, slug, "1")
    lid = _add(repo, se, uid, slug.split("-bayonne")[0].replace("-", " ").title() + " #1", status=status)
    _event(repo, uid, se, "2026-10-01", "active")
    _event(repo, uid, se, "2026-10-14", "rented")
    return lid, uid


def _relisted(repo, old_se=5000, new_se=5200, slug="9-cedar-st-bayonne", old_status="active", old_notes=""):
    """One apartment listed again: the older listing was last seen before the newer one appeared."""
    uid = _unit(repo, slug, "2")
    old = _add(repo, old_se, uid, "9 Cedar Street #2", seen=OLD, status=old_status, notes=old_notes)
    new = _add(repo, new_se, uid, "9 Cedar Street #2", seen=T0)
    _seen_in_search(repo, old, OLD)                                # a search showed the old one...
    _seen_in_search(repo, new, T0)                                 # ...a later one the new one, not the old
    return old, new


def _status(repo, lid):
    return repo.get_listing(lid).status


def _tidy_rows(repo, action=None):
    with closing(repo._conn()) as conn:
        rows = conn.execute("SELECT listing_id, payload FROM decision_log WHERE event_type = 'tidy' ORDER BY id").fetchall()
    out = [(r["listing_id"], json.loads(r["payload"])) for r in rows]
    return [r for r in out if action is None or r[1].get("action") == action]


# --------------------------------------------------------------------------- #
#  Signal 1: StreetEasy says it left the market                                 #
# --------------------------------------------------------------------------- #
def test_streeteasy_saying_rented_moves_it_to_the_shelf_by_itself(repo):
    lid, _ = _rented(repo)
    keeper = _add(repo, 5300, _unit(repo, "5-elm-st-bayonne", "3"), "5 Elm Street #3")
    before = repo.count_listings()

    res = tidy.sweep(repo, "test")
    assert _status(repo, lid) == "off_market"
    assert _status(repo, keeper) == "active"
    assert res["retired"] == [{"id": lid, "kind": "off_market"}]
    assert repo.count_listings() == before                       # nothing deleted (I6)
    (row_lid, p), = _tidy_rows(repo, "retire")
    assert row_lid == lid and p["by"] == "sweep" and p["prior_status"] == "active"
    assert "rented on 2026-10-14" in p["why"]
    # it leaves the list, and the shelf shows it with the reason
    assert lid not in {l.id for l, _ in services.ranked(repo, statuses=list(tidy.ACTIVE))}
    shelf = tidy.shelf(repo)
    assert [r["listing"].id for r in shelf["off_market"]] == [lid]
    assert shelf["off_market"][0]["move"]["why"] == p["why"]


def test_a_search_sighting_after_the_evidence_keeps_it_listed(repo):
    lid, _ = _rented(repo)
    _seen_in_search(repo, lid, "2026-10-16T09:00:00+00:00")       # after Nest learned "rented"
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "active"
    assert not tidy.plan(repo)["proposals"]


def test_a_search_sighting_before_the_evidence_does_not(repo):
    lid, _ = _rented(repo)
    _seen_in_search(repo, lid, "2026-10-13T09:00:00+00:00")       # before: the history is newer
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "off_market"


def test_a_listing_the_sweep_moved_comes_back_when_it_shows_up_again(repo):
    lid, _ = _rented(repo)
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "off_market"
    _seen_in_search(repo, lid, "2026-10-18T09:00:00+00:00")
    res = tidy.sweep(repo, "test")
    assert _status(repo, lid) == "active" and res["restored"] == [lid]
    (_, p), = _tidy_rows(repo, "restore")
    assert p["by"] == "sweep" and "search showed it again" in p["why"]


def test_its_own_detail_page_captured_later_reconfirms_the_event(repo):
    lid, _ = _rented(repo)
    _seen_in_search(repo, lid, "2026-10-16T09:00:00+00:00")       # a search showed it after "rented"...
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "active"
    with closing(repo._conn()) as conn:                            # ...then its own page, still "rented"
        conn.execute("INSERT INTO listing_observations (listing_id, captured_at, page_kind, rent, fields_json, "
                     "created_at) VALUES (?,?,?,?,?,?)", (lid, "2026-10-17T09:00:00+00:00", "detail", 1900, "{}",
                                                           "2026-10-17T09:00:00+00:00"))
        conn.commit()
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "off_market"


def test_a_newer_active_event_brings_it_back_to_its_old_status(repo):
    lid, uid = _rented(repo, status="active")
    tidy.sweep(repo, "test")
    _event(repo, uid, 5100, "2026-10-17", "active", learned="2026-10-18T00:00:00+00:00")
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "active"


def test_the_newest_event_decides_within_one_date_by_when_nest_learned_it(repo):
    uid = _unit(repo, "3-ash-st-bayonne", "1")
    lid = _add(repo, 5400, uid, "3 Ash Street #1")
    _event(repo, uid, 5400, "2026-10-14", "active", learned="2026-10-14T08:00:00+00:00")
    _event(repo, uid, 5400, "2026-10-14", "no_longer_available", learned="2026-10-15T08:00:00+00:00")
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "off_market"


def test_a_price_change_is_not_leaving_the_market(repo):
    uid = _unit(repo, "4-fir-st-bayonne", "1")
    lid = _add(repo, 5500, uid, "4 Fir Street #1")
    _event(repo, uid, 5500, "2026-10-01", "active")
    _event(repo, uid, 5500, "2026-10-09", "event")
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "active"


def test_a_rejected_fossil_is_never_touched(repo):
    lid, _ = _rented(repo, status="rejected")
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "rejected"


# --------------------------------------------------------------------------- #
#  Alyssa's reactions: proposals only                                           #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("status", ["liked", "saved", "undecided"])
def test_a_listing_alyssa_reacted_to_only_becomes_a_proposal(repo, status):
    lid, _ = _rented(repo, status=status)
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == status
    (prop,) = tidy.plan(repo)["proposals"]
    assert prop["kind"] == "off_market" and prop["listing_id"] == lid
    assert prop["guards"] == [f"Alyssa marked it {status}"]


def test_the_maker_applies_restores_and_the_same_evidence_never_asks_again(repo):
    lid, uid = _rented(repo, status="liked")
    key = tidy.plan(repo)["proposals"][0]["key"]
    res = tidy.apply(repo, [key])
    assert res["applied"] == 1 and _status(repo, lid) == "off_market"
    (_, p), = _tidy_rows(repo, "retire")
    assert p["by"] == "maker" and p["prior_status"] == "liked"

    assert tidy.restore(repo, [lid])["restored"] == 1
    assert _status(repo, lid) == "liked"                          # back to her reaction
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "liked" and not tidy.plan(repo)["proposals"]
    # new evidence asks again
    _event(repo, uid, 5100, "2026-10-19", "no_longer_available", learned="2026-10-19T12:00:00+00:00")
    assert [m["listing_id"] for m in tidy.plan(repo)["proposals"]] == [lid]


def test_keep_records_and_stops_the_question(repo):
    lid, _ = _rented(repo, status="saved")
    key = tidy.plan(repo)["proposals"][0]["key"]
    assert tidy.keep(repo, [key])["kept"] == 1
    assert _status(repo, lid) == "saved" and not tidy.plan(repo)["proposals"]
    (_, p), = _tidy_rows(repo, "keep")
    assert p["key"] == key and p["by"] == "maker"


def test_a_stale_key_is_skipped_never_guessed(repo):
    lid, _ = _rented(repo, status="liked")
    res = tidy.apply(repo, ["off:999:2026-10-14:rented", "rep:1>2"])
    assert res["applied"] == 0 and res["skipped"] == 2 and _status(repo, lid) == "liked"


def test_her_click_between_the_plan_and_the_write_wins(repo, monkeypatch):
    lid, _ = _rented(repo)
    real_plan = tidy.plan

    def plan_then_like(r):
        p = real_plan(r)
        r.set_listing_status(lid, "liked")                         # she likes it meanwhile
        return p

    monkeypatch.setattr(tidy, "plan", plan_then_like)
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "liked"                          # compare-and-set skipped the move


# --------------------------------------------------------------------------- #
#  Signal 2: a newer listing of the same apartment                              #
# --------------------------------------------------------------------------- #
def test_an_apartment_listed_again_shelves_the_older_listing_by_itself(repo):
    old, new = _relisted(repo)
    assert any(set(f) == {old, new} for f in services.compute_dedup(repo)["folds"])
    res = tidy.sweep(repo, "test")
    assert _status(repo, old) == "replaced" and _status(repo, new) == "active"
    assert res["retired"] == [{"id": old, "kind": "replaced"}]
    (_, p), = _tidy_rows(repo, "retire")
    assert p["keeper_id"] == new and "listed again as #%d" % new in p["why"] and "same unit #2" in p["why"]
    assert ("This listing was last in a StreetEasy search on 2026-09-20; the searches from 2026-10-10 "
            f"show #{new} and not it") in p["why"]
    # the list now shows one card for the apartment, the newer listing
    rows = services.ranked_grouped(repo, statuses=list(tidy.ACTIVE))
    assert [r["listing"].id for r in rows] == [new] and not rows[0]["fold"]


def test_two_ads_live_together_stay_one_folded_card(repo):
    """D8: a cross-post (the broker's ad and a repost, both live) is never "listed again"."""
    uid = _unit(repo, "7-pine-st-bayonne", "4")
    a = _add(repo, 5000, uid, "7 Pine Street #4", seen="2026-10-19T22:01:00+00:00")
    b = _add(repo, 5200, uid, "7 Pine Street #4", seen="2026-10-19T22:01:55+00:00")
    assert any(set(f) == {a, b} for f in services.compute_dedup(repo)["folds"])
    tidy.sweep(repo, "test")
    assert _status(repo, a) == "active" and _status(repo, b) == "active"
    assert not tidy.plan(repo)["proposals"]
    rows = services.ranked_grouped(repo, statuses=list(tidy.ACTIVE))
    assert len(rows) == 1 and rows[0]["fold"]["n"] == 2              # still one card on the list


def test_one_ad_recorded_twice_is_not_listed_again(repo):
    uid = _unit(repo, "8-pine-st-bayonne", "4")
    a = _add(repo, 5000, uid, "8 Pine Street #4", seen=OLD, url="https://streeteasy.com/rental/5000")
    b = _add(repo, 5000, uid, "8 Pine Street #4", seen=T0, url="https://streeteasy.com/building/8-pine/4")
    tidy.sweep(repo, "test")
    assert _status(repo, a) == "active" and _status(repo, b) == "active"


def test_the_later_window_leads_when_ids_or_dates_are_missing(repo):
    """The review's case: one listing without a StreetEasy ID or an on-market date."""
    uid = _unit(repo, "10-pine-st-bayonne", "4")
    first = _add(repo, 5000, uid, "10 Pine Street #4", seen="2026-08-20T12:00:00+00:00")
    later = _add(repo, None, uid, "10 Pine Street #4", seen=T0, url="https://streeteasy.com/building/10-pine/4")
    _seen_in_search(repo, first, "2026-08-20T12:00:00+00:00")
    _seen_in_search(repo, later, T0)
    tidy.sweep(repo, "test")
    assert _status(repo, first) == "replaced" and _status(repo, later) == "active"


def test_never_seen_together_without_a_later_search_is_left_alone(repo):
    """The July backfill: each listing seen once, days apart, and no search since. That proves
    nothing about the older one being gone, so the fold stays one card (no move, no question)."""
    uid = _unit(repo, "12-pine-st-bayonne", "1")
    a = _add(repo, 5089693, uid, "12 Pine Street #1", seen="2026-07-02T13:24:11+00:00")
    b = _add(repo, 5077652, uid, "12 Pine Street #1", seen="2026-07-05T02:57:35+00:00")
    tidy.sweep(repo, "test")
    assert _status(repo, a) == "active" and _status(repo, b) == "active"
    assert not tidy.plan(repo)["proposals"]


def test_one_evening_of_runs_is_one_session_and_proves_nothing(repo):
    """Second review, finding 1: a broker ad at 20:00 and its repost at 21:30 the same evening are
    seen in one search session, so the repost does not prove the broker ad was gone."""
    uid = _unit(repo, "16-pine-st-bayonne", "1")
    a = _add(repo, 5000, uid, "16 Pine Street #1", seen="2026-10-19T20:00:00+00:00")
    b = _add(repo, 5900, uid, "16 Pine Street #1", seen="2026-10-19T21:30:00+00:00")
    _seen_in_search(repo, a, "2026-10-19T20:00:00+00:00")
    _seen_in_search(repo, b, "2026-10-19T21:30:00+00:00")
    tidy.sweep(repo, "test")
    assert _status(repo, a) == "active" and not tidy.plan(repo)["proposals"]


def test_an_older_listing_never_found_by_a_search_is_not_proven_gone(repo):
    uid = _unit(repo, "18-pine-st-bayonne", "1")
    a = _add(repo, 5000, uid, "18 Pine Street #1", seen=OLD)        # seen only on its own page
    b = _add(repo, 5900, uid, "18 Pine Street #1", seen=T0)
    _seen_in_search(repo, b, T0)
    tidy.sweep(repo, "test")
    assert _status(repo, a) == "active" and not tidy.plan(repo)["proposals"]


def test_an_older_listing_that_asked_more_waits(repo):
    old, new = _relisted(repo)
    l = repo.get_listing(old)
    l.rent = 2100
    repo.update_listing(l)
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"
    (prop,) = tidy.plan(repo)["proposals"]
    assert prop["guards"][0].startswith("the older listing asked a higher rent")


def test_no_listed_again_against_a_newest_listing_that_left_the_market(repo):
    old, new = _relisted(repo)
    with closing(repo._conn()) as conn:
        uid = conn.execute("SELECT unit_id FROM listings WHERE id = ?", (new,)).fetchone()[0]
    _event(repo, uid, 5200, "2026-10-14", "rented")
    tidy.sweep(repo, "test")
    assert _status(repo, new) == "off_market" and _status(repo, old) == "active"


def test_keep_on_back_on_the_market_asks_again_on_newer_evidence(repo):
    lid, _ = _rented(repo, status="liked")
    tidy.apply(repo, [tidy.plan(repo)["proposals"][0]["key"]])     # the maker moves it
    _seen_in_search(repo, lid, "2099-01-01T00:00:00+00:00")
    (back,) = tidy.plan(repo)["proposals"]
    assert back["kind"] == "back"
    tidy.keep(repo, [back["key"]])
    assert not tidy.plan(repo)["proposals"]
    _seen_in_search(repo, lid, "2099-02-01T00:00:00+00:00")        # newer evidence asks again
    assert [m["kind"] for m in tidy.plan(repo)["proposals"]] == ["back"]


def test_ids_that_disagree_with_the_sightings_make_it_a_question(repo):
    uid = _unit(repo, "14-pine-st-bayonne", "1")
    newer_ad = _add(repo, 5200, uid, "14 Pine Street #1", seen=OLD)          # the higher ID, seen first
    older_ad = _add(repo, 5000, uid, "14 Pine Street #1", seen=T0)
    _seen_in_search(repo, newer_ad, OLD)
    _seen_in_search(repo, older_ad, T0)
    tidy.sweep(repo, "test")
    assert _status(repo, newer_ad) == "active"
    (prop,) = tidy.plan(repo)["proposals"]
    assert prop["guards"][0] == "the StreetEasy IDs say this listing is the newer advertisement"


def test_when_nest_cannot_tell_the_live_times_it_asks(repo, monkeypatch):
    old, new = _relisted(repo)
    monkeypatch.setattr(tidy, "_window", lambda l, facts: None if l.id == old else (1.0, 2.0))
    from nest.domain import dedup
    monkeypatch.setattr(dedup, "live_together", lambda a, b, fa, fb: None)
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"
    (prop,) = tidy.plan(repo)["proposals"]
    assert prop["guards"][0] == "Nest cannot tell whether the two were on the market at the same time"


@pytest.mark.parametrize("what, setup, guard", [
    ("photos", lambda r, old, new: _photos(r, old, 7), "the older listing has 7 photos, the newer 0"),
    ("description", None, "only the older listing has a description"),
    ("fact", None, "only the older listing knows: deposit"),
])
def test_an_older_listing_that_holds_more_waits_for_the_maker(repo, what, setup, guard):
    old, new = _relisted(repo, old_notes="Sunny corner unit." if what == "description" else "")
    if what == "fact":
        l = repo.get_listing(old)
        l.security_deposit = 1900
        repo.update_listing(l)
    if setup:
        setup(repo, old, new)
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"
    (prop,) = tidy.plan(repo)["proposals"]
    assert prop["kind"] == "replaced" and prop["keeper_id"] == new and guard in prop["guards"]
    # keep: both stay listed, and it never asks again for that pair
    tidy.keep(repo, [prop["key"]])
    assert not tidy.plan(repo)["proposals"]
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"


def test_an_older_listing_she_liked_waits_but_her_newer_one_may_replace(repo):
    old, new = _relisted(repo, old_status="liked")
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "liked"
    assert tidy.plan(repo)["proposals"][0]["guards"] == ["Alyssa marked the older listing liked"]


def test_a_possible_duplicate_is_merged_or_kept_apart_by_the_maker(repo):
    uid = _unit(repo, "11-birch-st-bayonne", "8")
    a = _add(repo, 5000, uid, "11 Birch Street #8")
    b = _add(repo, 5200, uid, "11 Birch Street #8")
    for lid, size in ((a, 700), (b, 600)):                         # one unit number, two sizes
        l = repo.get_listing(lid)
        l.sqft = size
        repo.update_listing(l)
    (prop,) = [m for m in tidy.plan(repo)["proposals"] if m["kind"] == "duplicate"]
    assert prop["pair"] == (a, b) and "size" in prop["why"]
    res = tidy.apply(repo, [prop["key"]])                          # the same place
    assert res["applied"] == 1
    assert any(set(f) == {a, b} for f in services.compute_dedup(repo)["folds"])
    # merged into one card; both ads are live together, so neither goes to the shelf (D8)
    assert _status(repo, a) == "active" and _status(repo, b) == "active"
    assert not tidy.plan(repo)["proposals"]


def test_keeping_a_possible_duplicate_apart_dismisses_it(repo):
    uid = _unit(repo, "11-birch-st-bayonne", "8")
    a = _add(repo, 5000, uid, "11 Birch Street #8")
    b = _add(repo, 5200, uid, "11 Birch Street #8")
    for lid, size in ((a, 700), (b, 600)):
        l = repo.get_listing(lid)
        l.sqft = size
        repo.update_listing(l)
    key = tidy.plan(repo)["proposals"][0]["key"]
    tidy.keep(repo, [key])
    assert frozenset((a, b)) in {frozenset(p) for p in repo.dismissed_pairs()}
    assert not tidy.plan(repo)["proposals"]


# --------------------------------------------------------------------------- #
#  Undo, restore, and the status race with captures                             #
# --------------------------------------------------------------------------- #
def test_undo_puts_back_everything_one_sweep_moved(repo):
    off, _ = _rented(repo)
    old, new = _relisted(repo)
    res = tidy.sweep(repo, "test")
    assert {r["id"] for r in res["retired"]} == {off, old}
    assert tidy.undo_sweep(repo, res["sweep_id"])["restored"] == 2
    assert _status(repo, off) == "active" and _status(repo, old) == "active"
    tidy.sweep(repo, "test")                                       # undone means kept: no re-move
    assert _status(repo, off) == "active" and _status(repo, old) == "active"


def test_a_put_back_is_not_overridden_by_the_other_rule(repo):
    """The review's case: an older ad that StreetEasy says was delisted, of an apartment listed
    again. Rule 1 moves it; the maker puts it back; rule 2 must not move it again by itself."""
    uid = _unit(repo, "9-cedar-st-bayonne", "2")
    old = _add(repo, 5000, uid, "9 Cedar Street #2", seen=OLD)
    new = _add(repo, 5200, uid, "9 Cedar Street #2", seen=T0)
    _seen_in_search(repo, old, OLD)
    _seen_in_search(repo, new, T0)
    _event(repo, uid, 5000, "2026-09-21", "delisted")
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "off_market"
    tidy.restore(repo, [old])
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"
    (prop,) = tidy.plan(repo)["proposals"]                        # at most a question
    assert prop["kind"] == "replaced" and "the maker kept it listed before" in prop["guards"]


def test_undo_then_sweep_does_not_move_it_by_the_other_rule(repo):
    uid = _unit(repo, "9-cedar-st-bayonne", "2")
    old = _add(repo, 5000, uid, "9 Cedar Street #2", seen=OLD)
    _add(repo, 5200, uid, "9 Cedar Street #2", seen=T0)
    _event(repo, uid, 5000, "2026-09-21", "delisted")
    res = tidy.sweep(repo, "test")
    tidy.undo_sweep(repo, res["sweep_id"])
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"


def test_keeping_both_holds_when_a_third_listing_arrives(repo):
    old, new = _relisted(repo)
    _photos(repo, old, 3)                                          # a guard, so it is a question
    key = tidy.plan(repo)["proposals"][0]["key"]
    tidy.keep(repo, [key])
    with closing(repo._conn()) as conn:
        uid = conn.execute("SELECT unit_id FROM listings WHERE id = ?", (old,)).fetchone()[0]
    third = _add(repo, 5400, uid, "9 Cedar Street #2", seen="2026-10-18T12:00:00+00:00")
    _seen_in_search(repo, third, "2026-10-18T12:00:00+00:00")       # a later session than the old one
    _photos(repo, third, 3)
    _photos(repo, new, 3)
    tidy.sweep(repo, "test")
    assert _status(repo, old) == "active"                          # not moved by itself as rep:old>third
    assert any(m["listing_id"] == old and "the maker kept it listed before" in m["guards"]
               for m in tidy.plan(repo)["proposals"])


def test_undo_also_reverses_a_sweeps_put_back(repo):
    lid, _ = _rented(repo)
    tidy.sweep(repo, "test")                                       # moved: StreetEasy says rented
    _seen_in_search(repo, lid, "2026-10-18T09:00:00+00:00")
    back = tidy.sweep(repo, "test")                                # put back: a search showed it
    assert _status(repo, lid) == "active" and back["restored"] == [lid]
    view = tidy.review(repo)
    assert next(s for s in view["sweeps"] if s["sweep_id"] == back["sweep_id"])["undoable"] == 1
    res = tidy.undo_sweep(repo, back["sweep_id"])
    assert res == {"restored": 0, "reshelved": 1} and _status(repo, lid) == "off_market"
    tidy.sweep(repo, "test")                                       # the maker's move holds...
    assert _status(repo, lid) == "off_market" and not tidy.plan(repo)["proposals"]
    _seen_in_search(repo, lid, "2099-01-01T00:00:00+00:00")        # ...until something newer
    tidy.sweep(repo, "test")
    assert _status(repo, lid) == "off_market"
    assert [m["kind"] for m in tidy.plan(repo)["proposals"]] == ["back"]


def test_the_evaluation_keeps_a_shelved_reaction(repo):
    from nest.scoring import evaluation
    lid, _ = _rented(repo, status="liked")
    tidy.apply(repo, [tidy.plan(repo)["proposals"][0]["key"]])
    assert _status(repo, lid) == "off_market"
    pos, _ = evaluation._labelled(repo)
    assert [l.id for l in pos] == [lid]


def test_an_enrichment_write_never_undoes_a_move(repo):
    lid, _ = _rented(repo)
    stale = repo.get_listing(lid)                                  # a capture read it before...
    tidy.sweep(repo, "test")                                       # ...the sweep moved it
    stale.notes = "a description the capture just read"
    repo.update_listing(stale, write_status=False)
    assert _status(repo, lid) == "off_market"
    assert repo.get_listing(lid).notes == "a description the capture just read"


def test_compute_dedup_reports_the_known_different_pairs(repo):
    uid_a = _unit(repo, "13-maple-st-bayonne", "3")
    uid_b = _unit(repo, "13-maple-st-bayonne-b", "7")
    a = _add(repo, 5000, uid_a, "13 Maple Street #3")
    b = _add(repo, 5200, uid_b, "13 Maple Street #7")
    info = services.compute_dedup(repo)
    assert (min(a, b), max(a, b)) in info["distinct"]
    assert tidy.weak_pairs(info) == []


# --------------------------------------------------------------------------- #
#  The schedule                                                                 #
# --------------------------------------------------------------------------- #
def test_the_first_sweep_is_due_at_once_then_daily(repo, monkeypatch):
    monkeypatch.setattr(tidy, "_latest_finished_harvest", lambda: None)
    assert tidy.due(repo)[0] == "daily"
    tidy.sweep(repo, "daily")
    assert tidy.due(repo) is None
    last = tidy._epoch(tidy.get_state(repo)["last_sweep_at"])
    assert tidy.due(repo, now=last + tidy.DAILY_S - 60) is None
    assert tidy.due(repo, now=last + tidy.DAILY_S + 1)[0] == "daily"


def test_a_sweep_follows_each_finished_harvest_run_once(repo, monkeypatch):
    monkeypatch.setattr(tidy, "_latest_finished_harvest", lambda: "20261020-101500")
    trig, run = tidy.due(repo)
    tidy.sweep(repo, trig, harvest_run=run)                        # the first ever sweep records the run
    assert tidy.due(repo) is None
    monkeypatch.setattr(tidy, "_latest_finished_harvest", lambda: "20261020-153000")
    trig, run = tidy.due(repo)
    assert trig == "after Harvest run 20261020-153000" and run == "20261020-153000"
    tidy.sweep(repo, trig, harvest_run=run)
    assert tidy.due(repo) is None


def test_a_harvest_counts_as_finished_only_on_its_own_final_report_or_long_quiet(monkeypatch):
    import os
    import time as _time

    monkeypatch.setattr(harvest, "history", lambda n=8: [{"id": "r1", "alive": True, "phase": "listings"}])
    assert tidy._latest_finished_harvest() is None                 # this server's run, still going
    paths = harvest._paths("r1")
    paths["status"].parent.mkdir(parents=True, exist_ok=True)
    # a run started from a terminal: this server reads it as not alive, but it is still writing
    monkeypatch.setattr(harvest, "history", lambda n=8: [{"id": "r1", "alive": False, "phase": "stopped"}])
    paths["status"].write_text(json.dumps({"phase": "listings"}), encoding="utf-8")
    assert tidy._latest_finished_harvest() is None
    old = _time.time() - tidy.HARVEST_QUIET_S - 60                 # ...or it died long ago
    os.utime(paths["status"], (old, old))
    assert tidy._latest_finished_harvest() == "r1"
    paths["status"].write_text(json.dumps({"phase": "done"}), encoding="utf-8")
    assert tidy._latest_finished_harvest() == "r1"                 # its own final report
    paths["status"].unlink()


def test_tick_sweeps_the_active_database_when_due(repo, monkeypatch):
    monkeypatch.setattr(tidy, "_latest_finished_harvest", lambda: None)
    lid, _ = _rented(repo)
    res = tidy.tick()
    assert res and res["trigger"] == "daily" and _status(repo, lid) == "off_market"
    assert tidy.tick() is None                                     # not due again today


def test_the_sweep_state_is_this_databases_own():
    from nest import databases
    assert tidy.STATE_KEY in databases.PER_DATABASE_SETTINGS


def test_listings_only_harvest_skips_the_shelf(tmp_path):
    import sqlite3
    db = tmp_path / "w.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE listings (id INTEGER PRIMARY KEY, url TEXT, address TEXT, neighborhood TEXT, "
                "unit_type TEXT, bedrooms REAL, rent REAL, status TEXT)")
    con.executemany("INSERT INTO listings (url, address, rent, status) VALUES (?,?,?,?)", [
        ("https://streeteasy.com/building/a/1", "1 A St", 1800, "active"),
        ("https://streeteasy.com/building/b/2", "2 B St", 1900, "off_market"),
        ("https://streeteasy.com/building/c/3", "3 C St", 1900, "replaced"),
        ("https://streeteasy.com/building/d/4", "4 D St", 1900, "liked"),
    ])
    con.commit()
    con.close()
    assert [r["address"] for r in harvest.tool().stored_listings(db)] == ["1 A St", "4 D St"]


# --------------------------------------------------------------------------- #
#  The pages                                                                    #
# --------------------------------------------------------------------------- #
@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("NEST_ACCESS_TOKEN", raising=False)
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def test_the_review_page_shows_what_waits_and_what_the_sweep_will_do(client):
    from nest.repository import Repository
    repo = Repository()
    off, _ = _rented(repo)
    liked, _ = _rented(repo, se=5600, slug="2-oak-st-bayonne", status="liked")
    r = client.get("/duplicates")
    assert r.status_code == 200
    html = r.text
    assert "Duplicates &amp; off market" in html and "The next sweep will do this" in html
    assert f"#{off}" in html and "Left the market, but Alyssa reacted to it" in html
    assert "Sweep now" in html and "Apply the ticked ones" in html


def test_sweep_button_batch_apply_and_shelf_restore(client):
    from nest.repository import Repository
    repo = Repository()
    off, _ = _rented(repo)
    liked, _ = _rented(repo, se=5600, slug="2-oak-st-bayonne", status="liked")
    r = client.post("/duplicates/sweep", data={"next": "/duplicates"}, follow_redirects=False)
    assert r.status_code == 303 and "swept=" in r.headers["location"]
    assert _status(repo, off) == "off_market"
    page = client.get(r.headers["location"]).text
    assert "Tidy sweep (the maker&#39;s button)" in page

    key = tidy.plan(repo)["proposals"][0]["key"]
    r = client.post("/duplicates/batch", data={"p": [key], "do": "apply", "next": "/duplicates"},
                    follow_redirects=False)
    assert r.status_code == 303 and "applied=1" in r.headers["location"]
    assert _status(repo, liked) == "off_market"

    shelf = client.get("/off-market")
    assert shelf.status_code == 200 and "rented on 2026-10-14" in shelf.text and "Put back on the list" in shelf.text
    assert "Off market <b>2</b>" in client.get("/").text            # the Places tab counts the shelf
    detail = client.get(f"/listings/{liked}")
    assert "On the <a href=\"/off-market\">Off market</a> shelf" in detail.text

    r = client.post("/duplicates/restore", data={"listing": [liked], "next": "/off-market"},
                    follow_redirects=False)
    assert r.headers["location"].startswith("/off-market") and "restored=1" in r.headers["location"]
    assert _status(repo, liked) == "liked"


def test_a_bad_key_or_sweep_id_is_refused_quietly(client):
    r = client.post("/duplicates/batch", data={"p": ["<script>", "off:1"], "do": "apply"}, follow_redirects=False)
    assert r.status_code == 303 and "applied=0" in r.headers["location"]
    r = client.post("/duplicates/undo", data={"sweep": "not-hex"}, follow_redirects=False)
    assert r.status_code == 303 and "undone" not in r.headers["location"]


def test_with_a_token_the_pages_stay_open_and_the_actions_lock(client, monkeypatch):
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "a-long-enough-test-token-123")
    assert client.get("/duplicates").status_code == 200
    assert client.get("/off-market").status_code == 200
    for path in ("/duplicates/sweep", "/duplicates/batch", "/duplicates/restore", "/duplicates/undo"):
        r = client.post(path, data={}, headers={"accept": "application/json"}, follow_redirects=False)
        assert r.status_code == 401, path


def test_a_logged_out_viewer_sees_the_shelf_and_reasons_but_no_locked_form(client, monkeypatch):
    from nest.repository import Repository
    repo = Repository()
    off, _ = _rented(repo)
    liked, _ = _rented(repo, se=5600, slug="2-oak-st-bayonne", status="liked")
    tidy.sweep(repo, "test")
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "a-long-enough-test-token-123")
    for path in ("/off-market", f"/listings/{off}", "/duplicates"):
        html = client.get(path, headers={"accept": "text/html"}).text
        assert 'action="/duplicates/' not in html, path            # no form a viewer cannot send
    assert "rented on 2026-10-14" in client.get("/off-market").text  # the reason is open to all
    dup = client.get("/duplicates").text
    assert f"#{liked}" in dup and "Waits because: Alyssa marked it liked" in dup
