"""G20 §3.7 — "What the photos answer" on the listing page, its route, and the maker's page.

Load-bearing (I2 / I3 / I7, D4–D6, D19, D20): the panel is Full-only and shows, per field, the photos'
answer, what was done with it in honest words, the photos it rests on and the controls a person has.
Approving a photo answer IS setting the field by hand (D20): a ``from: 'human', via: 'photos'`` value
that counts in the score (the listing is rescored), undone by G18's Undo (a compare-and-swap).
Rejecting takes a filled value back and the answer is not used; undoing the rejection considers it
again under the same rules (the toast says what that gives — "used" only when it fills the field).
A stale page is refused and changes nothing; another site's POST is refused. The listing route is
PUBLIC (hers, like /facts); every maker route is ADMIN. Rendering the page and the maker page makes
ZERO vision calls; a paid read starts only with the confirm box, a vision key, and no more unread
photos than the page showed.
"""
import html
import json
import re
import sqlite3
import threading
import time

import pytest
from starlette.testclient import TestClient

from nest import data_foundation as df, db, services
from nest.enrichment import photo_evidence as pe
from nest.models import Listing
from nest.seed import default_preferences
from nest.vision import jobs, photo_answers, store as vstore
from nest.web import auth, photo_answers_view

HTML = {"accept": "text/html"}
WINDOW_REASON = "no window seen in a fully framed bedroom — a deal-breaker, held (D4, D5)"


# --------------------------------------------------------------------------- #
#  Helpers                                                                     #
# --------------------------------------------------------------------------- #
def _client():
    from nest.web.app import app
    return TestClient(app)


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3500)


def _add(repo, **kw):
    kw.setdefault("source", "streeteasy")
    kw.setdefault("rent", 2400.0)
    kw.setdefault("neighborhood", "Chelsea")
    kw.setdefault("address", "20 Photo St")
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, repo.get_listing(l.id), log=False)
    return l.id


def _q(sql, *args):
    conn = db.connect()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _gallery(lid, n=3):
    """``n`` readable gallery photos (CDN urls, no local file) for listing ``lid``; their media ids."""
    conn = db.connect()
    ids = []
    try:
        for i in range(n):
            cur = conn.execute(
                "INSERT INTO listing_media (listing_id, source_url, variant, local_path, download_status, "
                "position, created_at) VALUES (?,?,?,?,?,?,?)",
                (lid, "https://img.example/%d/%d.webp" % (lid, i), "gallery", None, "done", i,
                 "2026-10-16T00:00:00"))
            ids.append(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    return ids


def _rollup(mids, **extra):
    """A hand-made ``answers.aggregate`` result: a seen dishwasher (fill) and a bedroom photo with no
    window (held: D4 absence, D5 deal-breaker)."""
    proposals = {
        "dishwasher": {"value": True, "state": "fill", "reason": "dishwasher seen", "media_ids": [mids[0]],
                       "cues": ["a dishwasher panel left of the sink"]},
        "has_bedroom_window": {"value": False, "state": "hold", "reason": WINDOW_REASON,
                               "media_ids": [mids[1]], "cues": ["four solid walls, no window"]},
    }
    proposals.update(extra.pop("proposals", {}))
    out = {"proposals": proposals, "conflicts": {}, "photos": {"analyzed": 2, "raw_only": 0, "by_class": {}},
           "light": {}}
    out.update(extra)
    return out


def _apply(repo, lid, rollup):
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rep = df.apply_photo_evidence(conn, lid, rollup, engine=photo_answers.SURVIVOR, model="gpt-5-mini",
                                      engine_version="4", read_at="2026-10-16T12:00:00")
        conn.commit()
    finally:
        conn.close()
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    return rep


def _listing(repo, **kw):
    """A scored listing with three gallery photos whose photos were read: dishwasher filled, the
    bedroom window held."""
    lid = _add(repo, **kw)
    mids = _gallery(lid)
    _apply(repo, lid, _rollup(mids))
    return lid, mids


def _attrs(lid):
    return json.loads(_q("SELECT attributes FROM listings WHERE id = ?", lid)[0][0])


def _score_id(lid):
    return _q("SELECT MAX(id) FROM scores WHERE listing_id = ?", lid)[0][0]


def _events(lid, event):
    return [json.loads(r[0]) for r in _q(
        "SELECT payload FROM decision_log WHERE listing_id = ? AND event_type = ? ORDER BY id", lid, event)]


def _post(c, lid, **data):
    return c.post(f"/listings/{lid}/photo-answers", data=data, follow_redirects=False)


def _section_of(page, idx):
    s = page.rindex("<section", 0, idx)
    return page[s:page.index(">", s) + 1]


def _row(page, field):
    i = page.index(f'id="pa-{field}"')
    return page[i:page.index("</li>", i)]


def _status(lid, field):
    return pe.status(_attrs(lid)).get(field)


def _wait_for_jobs(timeout=10.0):
    done = threading.Event()
    for _ in range(int(timeout / 0.05)):
        if not jobs.running():
            return True
        done.wait(0.05)
    return not jobs.running()


@pytest.fixture(autouse=True)
def _no_vision_job_left_running():
    """No photo job outlives its test (or writes into the next test's database)."""
    yield
    jobs.stop()
    _wait_for_jobs()


# --------------------------------------------------------------------------- #
#  The panel                                                                   #
# --------------------------------------------------------------------------- #
def test_the_panel_builder_rows_words_photos_and_controls(repo):
    _seed(repo)
    lid, mids = _listing(repo)
    photos = [{"local": None, "url": "https://img.example/%d/%d.webp" % (lid, i), "media_id": m}
              for i, m in enumerate(mids[1:], start=1)]           # mids[0] is not in this page's gallery
    pan = photo_answers_view.panel(repo.get_listing(lid), photos)
    rows = {r["field"]: r for r in pan["rows"]}
    assert [r["field"] for r in pan["rows"]] == ["has_bedroom_window", "dishwasher"]   # FIELDS order
    dw, win = rows["dishwasher"], rows["has_bedroom_window"]
    assert dw["status"] == "filled" and dw["words"] == "used — from the photos" and dw["value"] == "yes"
    assert dw["photos"] == [] and dw["missing"] == 1                    # a cited photo not in the gallery
    assert dw["approve"] and dw["reject"] and dw["seen"] == df.reading_token(True)
    assert win["status"] == "held" and win["words"] == "waiting for your approval — not used yet"
    assert [p["media_id"] for p in win["photos"]] == [mids[1]] and win["photos"][0]["n"] == 1
    assert win["cues"] == ["four solid walls, no window"] and win["reason"] == WINDOW_REASON
    assert win["seen"] == df.reading_token(False) and not win["unreject_at"] and not win["undo_at"]
    h = pan["header"]
    assert (h["engine"], h["version"], h["model"], h["date"]) == (photo_answers.SURVIVOR, "4", "gpt-5-mini",
                                                                  "2026-10-16")
    assert (h["analyzed"], h["gallery"], h["unread"]) == (2, 2, 0) and pan["held"] == 1


def test_no_record_means_no_panel_and_an_honest_empty_state(repo):
    _seed(repo)
    lid = _add(repo)
    _gallery(lid)
    assert photo_answers_view.panel(repo.get_listing(lid), []) is None
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
    i = page.index('id="photo-answers"')
    assert "data-full" in _section_of(page, i)
    sec = page[i:page.index("</section>", i)]
    assert "What the photos answer" in sec and "No photo answers are recorded for this listing yet" in sec
    assert "pa-form" not in sec and 'id="pa-' not in sec


def test_the_panel_renders_in_a_full_only_block_with_one_row_per_field(repo):
    _seed(repo)
    lid, mids = _listing(repo)
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
    i = page.index('id="photo-answers"')
    assert "data-full" in _section_of(page, i)
    sec = page[i:page.index("</section>", i)]
    assert len(re.findall(r'<li class="fact pa-row', sec)) == 2
    assert 'id="pa-dishwasher"' in sec and 'id="pa-has_bedroom_window"' in sec and 'id="pa-laundry"' not in sec
    # every control and every row sits inside the Full-only block
    for m in re.finditer(r'class="pa-form"|class="pa-undo"|id="pa-[a-z_]+"', page):
        assert "data-full" in _section_of(page, m.start()), m.group(0)
    dw, win = _row(page, "dishwasher"), _row(page, "has_bedroom_window")
    assert "Used — from the photos." in dw and "a dishwasher panel left of the sink" in dw
    assert "Waiting for your approval — not used yet." in win and WINDOW_REASON in win
    for row in (dw, win):
        assert 'action="/listings/%d/photo-answers"' % lid in row
        assert 'value="approve"' in row and 'value="reject"' in row
        assert "Undo approval" not in row and "Undo rejection" not in row
    assert 'name="seen" value="false"' in win and 'name="seen" value="true"' in dw
    # thumbnails come from this page's gallery and link to the image
    assert 'src="https://img.example/%d/0.webp"' % lid in dw and 'href="https://img.example/%d/0.webp"' % lid in dw
    assert "1 answer waits for your approval" in sec
    # the dishwasher the photos saw is used; the held window is not written (D4, D5)
    a = _attrs(lid)
    assert a["dishwasher"] is True and a["derived"]["dishwasher"]["from"] == "photos"
    assert "has_bedroom_window" not in a and _status(lid, "has_bedroom_window") == "held"


def test_a_held_elevator_says_why_it_waits(repo):
    _seed(repo)
    lid = _add(repo, floor=6)
    mids = _gallery(lid)
    _apply(repo, lid, _rollup(mids, proposals={"walkup_or_elevator": {
        "value": "elevator", "state": "fill", "reason": "an elevator in the building", "media_ids": [mids[2]],
        "cues": ["elevator doors in the lobby"]}}))
    assert _status(lid, "walkup_or_elevator") == "held"                      # D19: a 6th floor
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
    row = _row(page, "walkup_or_elevator")
    assert "an elevator on a high or unknown floor needs your approval" in row and ">elevator<" in row


def test_a_held_answer_names_the_value_it_would_replace(repo):
    _seed(repo)
    lid = _add(repo, attributes={"has_bedroom_window": True})
    _apply(repo, lid, _rollup(_gallery(lid)))
    with _client() as c:
        row = _row(c.get(f"/listings/{lid}", headers=HTML).text, "has_bedroom_window")
    assert "If approved, it replaces yes (source not recorded)." in row


# --------------------------------------------------------------------------- #
#  The route                                                                   #
# --------------------------------------------------------------------------- #
def test_approve_sets_the_field_by_hand_from_the_photos_and_rescores(repo):
    _seed(repo)
    lid, mids = _listing(repo)
    other, _ = _listing(repo, address="9 Other St")
    with _client() as c:
        before, before_other = _score_id(lid), _score_id(other)   # inside: start-up may rescore once
        r = _post(c, lid, target="has_bedroom_window", verdict="approve", seen=df.reading_token(False))
        assert r.status_code == 303
        assert r.headers["location"] == f"/listings/{lid}?pa=approved#pa-has_bedroom_window"
        page = c.get(r.headers["location"], headers=HTML).text
    a = _attrs(lid)
    entry = a["derived"]["has_bedroom_window"]
    assert a["has_bedroom_window"] is False
    assert entry["from"] == "human" and entry["via"] == "photos" and entry["verdict"] == "confirm"
    assert entry["value"] is False and entry["photos"]["media_ids"] == [mids[1]]
    assert _status(lid, "has_bedroom_window") == "locked"
    assert _score_id(lid) > before and _score_id(other) == before_other   # only this listing is rescored
    assert _events(lid, "correction")[-1]["via"] == "photos"
    assert "Approved — set by hand from the photos&#39; answer. It counts in the score now" in page \
        or "Approved — set by hand from the photos' answer. It counts in the score now" in page
    row = _row(page, "has_bedroom_window")
    assert "Approved by you on" in row and "Undo approval" in row and 'value="approve"' not in row


def test_reject_of_a_filled_answer_takes_the_value_back(repo):
    _seed(repo)
    lid, _ = _listing(repo)
    with _client() as c:
        before = _score_id(lid)
        r = _post(c, lid, target="dishwasher", verdict="reject", seen=df.reading_token(True))
        assert r.headers["location"] == f"/listings/{lid}?pa=rejected#pa-dishwasher"
        page = c.get(r.headers["location"], headers=HTML).text
    a = _attrs(lid)
    assert "dishwasher" not in a and "dishwasher" not in (a.get("derived") or {})   # back to unknown
    assert _status(lid, "dishwasher") == "rejected" and pe.rejected(a)["dishwasher"]["value"] is True
    assert _score_id(lid) > before
    assert "Rejected — this answer is not used" in page
    row = _row(page, "dishwasher")
    assert re.search(r"Rejected by you on \d{4}-\d{2}-\d{2} — not used\.", row)
    assert "Undo rejection" in row and 'value="approve"' not in row and 'value="reject"' not in row


def _toast(page):
    page = html.unescape(page)
    i = page.index("pa-toast")
    return page[i:page.index("</div>", i)]


def test_undo_rejection_uses_the_answer_again(repo):
    _seed(repo)
    lid, _ = _listing(repo)
    with _client() as c:
        _post(c, lid, target="dishwasher", verdict="reject", seen=df.reading_token(True))
        at = pe.rejected(_attrs(lid))["dishwasher"]["at"]
        r = _post(c, lid, target="dishwasher", verdict="unreject", at="2001-01-01T00:00:00")
        assert r.headers["location"] == f"/listings/{lid}?pa=moved#photo-answers"   # a stale undo: nothing
        assert _status(lid, "dishwasher") == "rejected"
        r = _post(c, lid, target="dishwasher", verdict="unreject", at=at)
        assert r.headers["location"] == f"/listings/{lid}?pa=unrejected-used#pa-dishwasher"
        page = c.get(r.headers["location"], headers=HTML).text
    a = _attrs(lid)
    assert a["dishwasher"] is True and a["derived"]["dishwasher"]["from"] == "photos"
    assert _status(lid, "dishwasher") == "filled" and not pe.rejected(a)
    assert "the photos' answer is used again" in _toast(page)        # it fills the field: "used" is true


def test_undoing_the_rejection_of_a_held_answer_never_says_it_is_used(repo):
    """C17: a held answer comes back HELD — the toast says it waits, never that it is used."""
    _seed(repo)
    lid, _ = _listing(repo)
    with _client() as c:
        _post(c, lid, target="has_bedroom_window", verdict="reject", seen=df.reading_token(False))
        at = pe.rejected(_attrs(lid))["has_bedroom_window"]["at"]
        r = _post(c, lid, target="has_bedroom_window", verdict="unreject", at=at)
        assert r.headers["location"] == f"/listings/{lid}?pa=unrejected-held#pa-has_bedroom_window"
        page = c.get(r.headers["location"], headers=HTML).text
    assert _status(lid, "has_bedroom_window") == "held" and "has_bedroom_window" not in _attrs(lid)
    toast = _toast(page)
    assert "back to waiting for your approval" in toast and "not used until you approve it" in toast
    assert "used again" not in toast and "is used" not in toast
    assert "Waiting for your approval — not used yet." in html.unescape(_row(page, "has_bedroom_window"))


def test_approving_a_rejected_answer_is_refused_and_changes_nothing(repo):
    """C32: the PUBLIC route refuses to approve an answer a person rejected (undo the rejection first)."""
    _seed(repo)
    lid, _ = _listing(repo)
    with _client() as c:
        _post(c, lid, target="dishwasher", verdict="reject", seen=df.reading_token(True))
        before_attrs, before_score = _attrs(lid), _score_id(lid)
        n_log = _q("SELECT COUNT(*) FROM decision_log")[0][0]
        r = _post(c, lid, target="dishwasher", verdict="approve", seen=df.reading_token(True))
        assert r.headers["location"] == f"/listings/{lid}?pa=bad#photo-answers"
    assert _attrs(lid) == before_attrs and _score_id(lid) == before_score
    assert _q("SELECT COUNT(*) FROM decision_log")[0][0] == n_log
    assert _status(lid, "dishwasher") == "rejected" and not _events(lid, "correction")


def test_a_held_window_blocks_the_listing_only_once_approved_through_the_route(repo):
    """D5 end to end: a held has_bedroom_window=False is not written, so the deal-breaker does not fire;
    Approve on the listing page writes it by hand and the rescored listing IS blocked."""
    _seed(repo)
    lid, _ = _listing(repo)
    assert _status(lid, "has_bedroom_window") == "held"
    assert repo.latest_score(lid).blocked is False
    with _client() as c:
        assert repo.latest_score(lid).blocked is False                  # start-up may rescore: still not blocked
        r = _post(c, lid, target="has_bedroom_window", verdict="approve", seen=df.reading_token(False))
        assert r.headers["location"] == f"/listings/{lid}?pa=approved#pa-has_bedroom_window"
    assert _attrs(lid)["has_bedroom_window"] is False
    assert repo.latest_score(lid).blocked is True


def test_undo_approval_puts_the_prior_value_back(repo):
    _seed(repo)
    lid = _add(repo, attributes={"has_bedroom_window": True})
    _apply(repo, lid, _rollup(_gallery(lid)))
    with _client() as c:
        _post(c, lid, target="has_bedroom_window", verdict="approve", seen=df.reading_token(False))
        assert _attrs(lid)["has_bedroom_window"] is False
        at = _attrs(lid)["derived"]["has_bedroom_window"]["at"]
        r = _post(c, lid, target="has_bedroom_window", verdict="undo", at="2001-01-01T00:00:00")
        assert r.headers["location"] == f"/listings/{lid}?pa=moved#photo-answers"
        before = _score_id(lid)
        r = _post(c, lid, target="has_bedroom_window", verdict="undo", at=at)
        assert r.headers["location"] == f"/listings/{lid}?pa=undone#pa-has_bedroom_window"
        page = c.get(r.headers["location"], headers=HTML).text
    a = _attrs(lid)
    assert a["has_bedroom_window"] is True and "has_bedroom_window" not in (a.get("derived") or {})
    assert _status(lid, "has_bedroom_window") == "held" and _score_id(lid) > before
    assert _events(lid, "correction")[-1]["undo_of"] == at
    assert "Undone — the earlier value and its source are back." in page
    assert 'value="approve"' in _row(page, "has_bedroom_window")


def test_a_stale_page_is_refused_and_changes_nothing(repo):
    _seed(repo)
    lid, _ = _listing(repo)
    with _client() as c:
        before_attrs, before_score = _attrs(lid), _score_id(lid)
        n_log = _q("SELECT COUNT(*) FROM decision_log")[0][0]
        r = _post(c, lid, target="dishwasher", verdict="approve", seen=df.reading_token(False))
        assert r.headers["location"] == f"/listings/{lid}?pa=stale#photo-answers"
        page = c.get(r.headers["location"], headers=HTML).text
        r = _post(c, lid, target="dishwasher", verdict="reject", seen=df.reading_token(False))
        assert r.headers["location"] == f"/listings/{lid}?pa=stale#photo-answers"
        for bad in ({"target": "rent", "verdict": "approve"}, {"target": "dishwasher", "verdict": "flip"}):
            assert _post(c, lid, **bad).headers["location"] == f"/listings/{lid}?pa=bad#photo-answers"
    assert "changed since this page was loaded, so nothing was saved" in page
    assert _attrs(lid) == before_attrs and _score_id(lid) == before_score
    assert _q("SELECT COUNT(*) FROM decision_log")[0][0] == n_log


def test_a_cross_site_post_is_refused(repo):
    _seed(repo)
    lid, _ = _listing(repo)
    with _client() as c:
        before = _attrs(lid)
        for headers in ({"sec-fetch-site": "cross-site"}, {"origin": "https://evil.example"}):
            r = c.post(f"/listings/{lid}/photo-answers", headers=headers, follow_redirects=False,
                       data={"target": "dishwasher", "verdict": "reject", "seen": df.reading_token(True)})
            assert r.status_code == 403
        r = c.post(f"/listings/{lid}/photo-answers?_ds=some-other-dataset", headers={"accept": "application/json"},
                   data={"target": "dishwasher", "verdict": "reject", "seen": df.reading_token(True)})
        assert r.status_code == 409                                         # the G17 dataset stamp
    assert _attrs(lid) == before and not _events(lid, "correction")


# --------------------------------------------------------------------------- #
#  Access, and $0 on render                                                    #
# --------------------------------------------------------------------------- #
MAKER = [("GET", "/develop/photo-answers"), ("POST", "/develop/photo-answers/apply"),
         ("POST", "/develop/photo-answers/read"), ("POST", "/develop/photo-answers/stop"),
         ("GET", "/develop/photo-answers/status")]


def test_the_listing_route_is_public_and_the_maker_routes_are_admin(repo, monkeypatch):
    key = ("POST", "/listings/{listing_id}/photo-answers")
    assert auth.ROUTE_POLICY[key] == auth.PUBLIC and auth.classify("POST", "/listings/7/photo-answers") == auth.PUBLIC
    for method, path in MAKER:
        assert auth.ROUTE_POLICY[(method, path)] == auth.ADMIN and auth.classify(method, path) == auth.ADMIN
    _seed(repo)
    lid, _ = _listing(repo)
    monkeypatch.setenv("NEST_ACCESS_TOKEN", "s3cret-Test-token_XYZ-0123456789")
    with _client() as c:
        for method, path in MAKER:
            r = c.request(method, path, follow_redirects=False)
            assert r.status_code == 401, path
        assert c.get("/develop/photo-answers", headers=HTML, follow_redirects=False).headers["location"] \
            .startswith("/login?")
        r = _post(c, lid, target="dishwasher", verdict="reject", seen=df.reading_token(True))
        assert r.status_code == 303 and "pa=rejected" in r.headers["location"]   # hers: open without a token


def _no_vision_calls(monkeypatch):
    """Make any vision send visible: the provider factory records instead of sending (never a network)."""
    from nest.vision import engines, provider
    calls = []

    class Recorder:
        name = "recorder"
        model = "gpt-5-mini"

        def available(self, settings=None):
            return True

        def complete_vision(self, *a, **k):
            calls.append(("vision", a, k))
            return None

        def complete_text(self, *a, **k):
            calls.append(("text", a, k))
            return None

    monkeypatch.setattr(engines, "get_vision_provider", lambda *a, **k: Recorder())
    monkeypatch.setattr(provider, "get_vision_provider", lambda *a, **k: Recorder())
    monkeypatch.setattr(provider, "available_vision", lambda settings=None: True)
    return calls


def test_rendering_the_page_and_the_maker_page_makes_zero_vision_calls(repo, monkeypatch):
    _seed(repo)
    lid, _ = _listing(repo)
    other = _add(repo, address="1 Unread St")
    _gallery(other, 4)                                        # unread photos: the estimate counts them
    calls = _no_vision_calls(monkeypatch)
    n_mv = _q("SELECT COUNT(*) FROM media_vision")[0][0]
    with _client() as c:
        page = c.get(f"/listings/{lid}?view=full", headers=HTML).text
        maker = c.get("/develop/photo-answers", headers=HTML).text
        assert c.get("/develop/photo-answers/status").status_code == 200
    assert "What the photos answer" in page
    assert "Photo answers" in maker and "estimated" in maker and 'name="confirm"' in maker
    assert 'name="unread" value="7"' in maker                 # 3 + 4 readable photos, none read by the survivor
    assert calls == [] and _q("SELECT COUNT(*) FROM media_vision")[0][0] == n_mv
    assert not _q("SELECT id FROM decision_log WHERE event_type = 'outbound_vision'")
    assert not _q("SELECT id FROM api_usage")


def test_the_estimate_counts_unread_photos_and_prices_them_as_an_estimate(repo):
    _seed(repo)
    lid = _add(repo)
    mids = _gallery(lid, 3)
    conn = db.connect()
    try:
        res = {"media_id": mids[0], "room_type": "unit_room:kitchen", "caption": "a kitchen",
               "features": [{"name": "dishwasher", "value": "present", "cue": "panel"}], "red_flags": [],
               "parse_status": "analyzed"}
        vstore.write_vision(conn, mids[0], lid, photo_answers.SURVIVOR, "gpt-5-mini", "h1", res, engine_version="4")
        vstore.write_vision(conn, mids[1], lid, photo_answers.SURVIVOR, "gpt-5-mini", "h2",
                            dict(res, media_id=mids[1]), engine_version="3")      # an older version
        est = photo_answers.estimate(conn)
    finally:
        conn.close()
    assert (est["photos"], est["read"], est["stale"], est["unread"]) == (3, 1, 1, 1)
    assert est["unread_listings"] == 1 and est["model"] == "gpt-5-mini"
    assert est["usd"] == round(1 * photo_answers.CALLS_PER_PHOTO[photo_answers.SURVIVOR] * est["per_call"], 2)
    assert est["per_call"] == photo_answers.FALLBACK_USD_PER_IMAGE_CALL     # no ledger rows here yet


# --------------------------------------------------------------------------- #
#  The maker's paid read: confirmed, keyed, bounded                            #
# --------------------------------------------------------------------------- #
def _job_key():
    s = jobs.status()
    return (s or {}).get("kind"), (s or {}).get("started")


def test_read_without_confirm_or_without_a_key_starts_nothing(repo, monkeypatch):
    _seed(repo)
    lid = _add(repo)
    _gallery(lid)
    before = _job_key()
    with _client() as c:
        r = c.post("/develop/photo-answers/read", data={"unread": "3", "model": "gpt-5-mini"}, follow_redirects=False)
        assert r.headers["location"] == "/develop/photo-answers?unconfirmed=1"
        r = c.post("/develop/photo-answers/read", data={"confirm": "1", "unread": "3"}, follow_redirects=False)
        assert r.headers["location"] == "/develop/photo-answers?nokey=1"          # no vision key in a test
        calls = _no_vision_calls(monkeypatch)
        r = c.post("/develop/photo-answers/read", data={"confirm": "1", "unread": "2"}, follow_redirects=False)
        assert r.headers["location"].startswith("/develop/photo-answers?changed=1")   # 3 unread > 2 confirmed
    assert _job_key() == before and calls == []
    assert not _q("SELECT id FROM media_vision") and not _q("SELECT id FROM decision_log WHERE event_type='outbound_vision'")


def test_a_confirmed_read_reads_then_applies_in_the_background(repo, monkeypatch):
    _seed(repo)
    lid = _add(repo)
    mids = _gallery(lid, 2)
    _no_vision_calls(monkeypatch)
    seen = []

    def fake_read(repo_, listing_id, engine_name=None, model=None, cancel=None, **_kw):
        """The survivor's reading, faked: a kitchen photo with a dishwasher, stored like the real one."""
        seen.append((listing_id, engine_name, model))
        conn = db.connect()
        try:
            for m in mids:
                vstore.write_vision(conn, m, listing_id, engine_name, model, "h%d" % m, {
                    "media_id": m, "room_type": "unit_room:kitchen", "caption": "a kitchen",
                    "features": [{"name": "room_in_full", "value": "most_of_room", "cue": "whole room"},
                                 {"name": "dishwasher", "value": "present", "cue": "a dishwasher door"}],
                    "red_flags": [], "parse_status": "analyzed"}, engine_version="4")
        finally:
            conn.close()
        return {"calls_made": len(mids), "fresh_analyzed": len(mids)}

    monkeypatch.setattr(photo_answers, "analyze_listing", fake_read)
    with _client() as c:
        r = c.post("/develop/photo-answers/read", data={"confirm": "1", "unread": "2", "model": "gpt-5-mini"},
                   follow_redirects=False)
        assert r.headers["location"] == "/develop/photo-answers?started=1&model=gpt-5-mini"
        assert _wait_for_jobs()
        assert jobs.status()["kind"] == "photo-read" and jobs.status()["status"] == "done"
        assert c.get("/develop/photo-answers/status").json()["kind"] == "photo-read"
    assert seen == [(lid, photo_answers.SURVIVOR, "gpt-5-mini")]
    a = _attrs(lid)
    assert a["dishwasher"] is True and a["derived"]["dishwasher"]["from"] == "photos"
    assert a["derived"]["dishwasher"]["media_ids"] == mids


def test_apply_reapplies_stored_readings_at_zero_cost(repo, monkeypatch):
    _seed(repo)
    lid = _add(repo)
    mids = _gallery(lid, 1)
    calls = _no_vision_calls(monkeypatch)
    conn = db.connect()
    try:
        vstore.write_vision(conn, mids[0], lid, photo_answers.SURVIVOR, "gpt-5-mini", "h", {
            "media_id": mids[0], "room_type": "unit_room:kitchen", "caption": "a kitchen",
            "features": [{"name": "dishwasher", "value": "present", "cue": "a dishwasher door"}],
            "red_flags": [], "parse_status": "analyzed"}, engine_version="4")
    finally:
        conn.close()
    with _client() as c:
        r = c.post("/develop/photo-answers/apply", follow_redirects=False)
        assert r.headers["location"] == "/develop/photo-answers?started=1"
        assert _wait_for_jobs() and jobs.status()["kind"] == "photo-apply"
    assert calls == [] and _attrs(lid)["dishwasher"] is True


def test_a_cross_site_maker_post_is_refused(repo):
    with _client() as c:
        for path in ("/develop/photo-answers/read", "/develop/photo-answers/apply", "/develop/photo-answers/stop"):
            r = c.post(path, data={"confirm": "1"}, headers={"sec-fetch-site": "cross-site"}, follow_redirects=False)
            assert r.status_code == 403, path


# --------------------------------------------------------------------------- #
#  The chips, the Simple tag, and a malformed record (G20 review)              #
# --------------------------------------------------------------------------- #
def _chip(page, label_start):
    i = page.index('<span class="kn-label">' + label_start)
    s = page.rindex("<li", 0, i)
    return page[s:page.index("</li>", i)]


def test_the_simple_view_tags_a_photo_filled_field_from_the_photos(repo):
    _seed(repo)
    lid = _add(repo)
    mids = _gallery(lid)
    _apply(repo, lid, _rollup(mids, proposals={"laundry": {
        "value": "in_unit", "state": "fill", "reason": "a washer in the unit", "media_ids": [mids[2]],
        "cues": ["a stacked washer-dryer in the closet"]}}))
    assert _status(lid, "laundry") == "filled"
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
    chip = _chip(page, "In-unit laundry")
    assert re.search(r'<span class="kn-tag" data-simple[^>]*>from the photos</span>', chip), chip


def test_a_photo_dispute_chip_links_to_what_the_photos_answer(repo):
    """C18: walk-up recorded at intake, the photos see an elevator — a photo dispute ('kept'). The chip
    points to the photos' row (in both views), never to the description panel."""
    _seed(repo)
    lid = _add(repo, floor=3, walkup_or_elevator="walkup")
    mids = _gallery(lid)
    _apply(repo, lid, _rollup(mids, proposals={"walkup_or_elevator": {
        "value": "elevator", "state": "fill", "reason": "an elevator in the building", "media_ids": [mids[2]],
        "cues": ["elevator doors in the lobby"]}}))
    assert _status(lid, "walkup_or_elevator") == "kept"
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        cards = c.get("/", headers=HTML).text
    chip = _chip(page, "Walk-up")
    assert "disputed" in chip
    assert 'href="#pa-walkup_or_elevator"' in chip and "See what the photos answer" in chip
    assert 'href="#facts"' not in chip and "See what we read" not in chip
    assert 'data-full' not in chip[chip.index('href="#pa-'):chip.index("See what the photos answer")]
    assert 'id="pa-walkup_or_elevator"' in page                         # the anchor exists
    assert f'href="/listings/{lid}#pa-walkup_or_elevator"' in cards      # the card chip too


def test_a_description_dispute_chip_still_links_to_what_we_read(repo):
    from nest.web import chips
    lst = Listing(id=1, walkup_or_elevator="walkup", attributes={"note_evidence": {"conflicts": [
        {"target": "walkup_or_elevator", "kind": "derived", "text": "elevator", "kept": "walkup",
         "kept_from": "amenities"}]}})                                  # G18's own conflict shape
    chip = chips.chip_states(lst)["elevator"]
    assert chip["state"] == "disputed" and chip["dispute_from"] == "description"
    assert chip["field"] == "walkup_or_elevator"
    assert chips.chip_states(Listing(id=2, walkup_or_elevator="walkup"))["elevator"]["dispute_from"] is None


def _malform(lid, **changes):
    a = _attrs(lid)
    rec = a["photo_evidence"]
    for path, value in changes.items():
        node = rec
        keys = path.split("__")
        for k in keys[:-1]:
            node = node[k]
        node[keys[-1]] = value
    conn = db.connect()
    try:
        conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(a), lid))
        conn.commit()
    finally:
        conn.close()


def test_a_malformed_photo_record_still_renders_the_page(repo):
    """S3: a record of another shape (say, from a hub on another version) never 500s the page — the
    panel coerces what it can, and a cue string is not shown one letter per cue."""
    _seed(repo)
    lid, mids = _listing(repo)
    _malform(lid, photos__analyzed="two", proposals__dishwasher__media_ids=5,
             proposals__dishwasher__cues="dishwasher", proposals__has_bedroom_window__dissent=[{"media_id": [1]}, "x"])
    pan = photo_answers_view.panel(repo.get_listing(lid), [])
    rows = {r["field"]: r for r in pan["rows"]}
    assert pan["header"]["analyzed"] == 0 and rows["dishwasher"]["photos"] == [] and rows["dishwasher"]["cues"] == []
    with _client() as c:
        r = c.get(f"/listings/{lid}", headers=HTML)
    assert r.status_code == 200 and 'id="pa-dishwasher"' in r.text
    assert "&ldquo;d&rdquo;" not in _row(r.text, "dishwasher")


def test_a_photo_record_the_panel_cannot_read_shows_the_unreadable_state(repo, monkeypatch):
    _seed(repo)
    lid, _ = _listing(repo)

    def boom(*a, **k):
        raise TypeError("a record of another shape")

    monkeypatch.setattr(photo_answers_view, "panel", boom)
    with _client() as c:
        r = c.get(f"/listings/{lid}", headers=HTML)
    assert r.status_code == 200
    i = r.text.index('id="photo-answers"')
    sec = html.unescape(r.text[i:r.text.index("</section>", i)])
    assert photo_answers_view.UNREADABLE in sec and 'id="pa-' not in sec


# --------------------------------------------------------------------------- #
#  The jobs say what they did (C20, C34)                                       #
# --------------------------------------------------------------------------- #
def test_a_job_note_is_kept_and_reported_errors_end_the_job_visibly():
    assert jobs.note("nothing runs") is False                        # no running job: ignored
    gate = threading.Event()

    def ok_run(cancel, bump):
        bump()
        jobs.note("1 listing(s) applied")

    ok, _snap = jobs.start("photo-apply", "t", 1, ok_run)
    assert ok and _wait_for_jobs()
    s = jobs.status()
    assert s["status"] == "done" and s["note"] == "1 listing(s) applied" and s["error"] is None

    def bad_run(cancel, bump):
        gate.wait(5)
        bump()
        jobs.note("0 listing(s) applied", error="1 of 1 listing(s) failed — first: #7 boom")

    ok, snap = jobs.start("photo-apply", "t", 1, bad_run)
    assert ok and snap["note"] is None
    gate.set()
    assert _wait_for_jobs()
    s = jobs.status()
    assert s["status"] == "done with errors" and s["error"].startswith("1 of 1 listing(s) failed")
    assert s["note"] == "0 listing(s) applied"


def test_an_apply_job_whose_listings_fail_says_so(repo, monkeypatch):
    _seed(repo)
    lid = _add(repo)
    mids = _gallery(lid, 1)
    _no_vision_calls(monkeypatch)
    conn = db.connect()
    try:
        vstore.write_vision(conn, mids[0], lid, photo_answers.SURVIVOR, "gpt-5-mini", "h", {
            "media_id": mids[0], "room_type": "unit_room:kitchen", "caption": "a kitchen",
            "features": [{"name": "dishwasher", "value": "present", "cue": "a dishwasher door"}],
            "red_flags": [], "parse_status": "analyzed"}, engine_version="4")
    finally:
        conn.close()

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(df, "apply_photo_evidence", locked)
    with _client() as c:
        assert c.post("/develop/photo-answers/apply", follow_redirects=False).headers["location"] \
            == "/develop/photo-answers?started=1"
        assert _wait_for_jobs()
        s = c.get("/develop/photo-answers/status").json()
        page = c.get("/develop/photo-answers", headers=HTML).text
    assert s["status"] == "done with errors"
    assert s["error"].startswith("1 of 1 listing(s) failed — first: #%d OperationalError: database is locked" % lid)
    assert "0 listing(s) applied" in s["note"]
    assert "1 of 1 listing(s) failed" in page and "0 listing(s) applied" in page   # the poller's JSON
    assert "dishwasher" not in _attrs(lid)


def test_run_note_counts_and_names_the_first_failure():
    text, err = photo_answers.run_note({"listings": 2, "calls": 5, "fresh": 4, "wrote": 1, "changed_fields": 2,
                                        "held": 1, "disputes": 0, "errors": [], "stopped": False}, read=True)
    assert text == ("5 photo(s) sent · 4 new reading(s) · 2 listing(s) applied · 1 changed (2 field(s)) · "
                    "1 newly held for approval · 0 new dispute(s)") and err is None
    text, err = photo_answers.run_note({"listings": 1, "errors": [{"listing_id": 9, "error": "KeyError: 'x'"},
                                                                  {"listing_id": 10, "error": "boom"}]}, read=True)
    assert err.startswith("2 of 3 listing(s) failed — first: #9 KeyError: 'x'")
    assert "Apply stored readings" in err


# --------------------------------------------------------------------------- #
#  The paid read is bounded by what was confirmed (C33, S1)                    #
# --------------------------------------------------------------------------- #
class _CountingReader:
    """A fake survivor provider (never a network): a kitchen with a dishwasher, confirmed by the
    refuter. ``sent`` records every (step, media_id) it is asked about."""

    name = "counting"
    model = "gpt-5-mini"

    def __init__(self, on_first=None):
        self.sent = []
        self.on_first = on_first

    def available(self, settings=None):
        return True

    def complete_vision(self, repo, purpose, image_paths, system, user_text, schema=None, listing_id=None,
                        media_id=None, image_labels=None):
        from nest.vision import questionnaire as qa
        if not self.sent and self.on_first is not None:
            self.on_first()
        step = purpose.split(":")[2] if purpose.count(":") >= 2 else ""
        self.sent.append((step, media_id))
        if step in ("check", "refute"):
            return {"class_ok": True, "room_ok": True,
                    "verdicts": [{"question": q, "confirmed": True, "cue": ""} for q in qa.FILL_QUESTIONS]}
        return {"photo_class": "unit_room", "room": "kitchen", "summary": "a kitchen",
                "answers": [{"question": "room_in_full", "answer": "most_of_room", "cue": "the whole room",
                             "confidence": "probable"},
                            {"question": "dishwasher", "answer": "present", "cue": "a dishwasher door",
                             "confidence": "probable"}]}

    def complete_text(self, *a, **k):
        return None


def _use_reader(monkeypatch, reader):
    from nest.vision import engines, provider
    monkeypatch.setattr(engines, "get_vision_provider", lambda *a, **k: reader)
    monkeypatch.setattr(provider, "get_vision_provider", lambda *a, **k: reader)
    monkeypatch.setattr(provider, "available_vision", lambda settings=None: True)


def test_a_confirmed_read_never_sends_a_photo_outside_its_snapshot(repo, monkeypatch):
    _seed(repo)
    a = _add(repo, address="1 First St")
    b = _add(repo, address="2 Second St")
    planned = _gallery(a, 1) + _gallery(b, 1)
    late = []

    def capture_lands_mid_run():                     # a recapture adds 3 photos to B while A is read
        conn = db.connect()
        try:
            for i in range(3):
                late.append(conn.execute(
                    "INSERT INTO listing_media (listing_id, source_url, variant, local_path, download_status, "
                    "position, created_at) VALUES (?,?,?,?,?,?,?)",
                    (b, "https://img.example/late/%d.webp" % i, "gallery", None, "done", 10 + i,
                     "2026-10-16T00:00:00")).lastrowid)
            conn.commit()
        finally:
            conn.close()

    reader = _CountingReader(on_first=capture_lands_mid_run)
    _use_reader(monkeypatch, reader)
    conn = db.connect()
    try:
        assert photo_answers.unread_plan(conn) == {a: [planned[0]], b: [planned[1]]}
    finally:
        conn.close()
    with _client() as c:
        r = c.post("/develop/photo-answers/read", data={"confirm": "1", "unread": "2", "model": "gpt-5-mini"},
                   follow_redirects=False)
        assert r.headers["location"] == "/develop/photo-answers?started=1&model=gpt-5-mini"
        assert _wait_for_jobs()
        s = jobs.status()
    assert len(late) == 3
    assert {mid for _step, mid in reader.sent} == set(planned)        # never a photo that landed mid-run
    assert s["status"] == "done" and s["label"].startswith("read photo answers · 2 photo(s) in 2 listing(s)")
    assert s["note"].startswith("2 photo(s) sent · 2 new reading(s) · 2 listing(s) applied")
    conn = db.connect()
    try:
        assert photo_answers.unread_plan(conn) == {b: late}            # they wait for the next confirmed run
    finally:
        conn.close()
    assert _attrs(a)["dishwasher"] is True and _attrs(b)["dishwasher"] is True


def test_analyze_listing_sends_only_the_allowed_photos_and_counts_cached_ones(repo, monkeypatch):
    from nest.vision import engines
    _seed(repo)
    lid = _add(repo)
    mids = _gallery(lid, 3)
    reader = _CountingReader()
    _use_reader(monkeypatch, reader)
    out = engines.analyze_listing(repo, lid, engine_name=photo_answers.SURVIVOR, model="gpt-5-mini",
                                  media_ids=[mids[1]])
    assert {m for _s, m in reader.sent} == {mids[1]} and out["calls_made"] == 1 and out["cached"] == 0
    out = engines.analyze_listing(repo, lid, engine_name=photo_answers.SURVIVOR, model="gpt-5-mini",
                                  media_ids=[mids[2]])
    assert {m for _s, m in reader.sent} == {mids[1], mids[2]} and out["cached"] == 1   # mids[1] from the cache
    assert [r["media_id"] for r in out["per_image"]] == [mids[1], mids[2]]             # mids[0]: not read


# --------------------------------------------------------------------------- #
#  One pooling rule for both buttons (C35)                                     #
# --------------------------------------------------------------------------- #
def _reading(lid, mid, model, *, dishwasher, version="4", room="kitchen"):
    feats = [{"name": "room_in_full", "value": "most_of_room", "cue": "the whole room"}]
    if dishwasher:
        feats.append({"name": "dishwasher", "value": "present", "cue": "a dishwasher door"})
    conn = db.connect()
    try:
        vstore.write_vision(conn, mid, lid, photo_answers.SURVIVOR, model, "h%d-%s" % (mid, model), {
            "media_id": mid, "room_type": "unit_room:" + room, "caption": "a " + room, "features": feats,
            "red_flags": [], "parse_status": "analyzed"}, engine_version=version)
    finally:
        conn.close()


def test_read_and_apply_pool_across_models_like_the_zero_cost_apply(repo, monkeypatch):
    """The kitchen photo was read by gpt-5-mini (a dishwasher); a later gpt-5 run read only the
    bathroom (the kitchen's gpt-5 call failed). Both paths pool the newest reading of each photo across
    models, so the dishwasher stays — and the record names both models."""
    _seed(repo)
    lid = _add(repo)
    kitchen, bath = _gallery(lid, 2)
    _reading(lid, kitchen, "gpt-5-mini", dishwasher=True)
    rep = photo_answers.apply_listing(repo, lid)
    assert rep["changes"] and _attrs(lid)["dishwasher"] is True
    assert _attrs(lid)["photo_evidence"]["model"] == "gpt-5-mini"
    _reading(lid, bath, "gpt-5", dishwasher=False, room="bathroom")
    monkeypatch.setattr(photo_answers, "analyze_listing", lambda *a, **k: {"calls_made": 1, "fresh_analyzed": 1})
    out = photo_answers.read_and_apply(repo, {lid: [kitchen, bath]}, "gpt-5")
    a = _attrs(lid)
    assert out["errors"] == [] and a["dishwasher"] is True                       # never retracted
    assert a["photo_evidence"]["model"] == "gpt-5, gpt-5-mini"
    assert a["derived"]["dishwasher"]["model"] == "gpt-5, gpt-5-mini"
    out = photo_answers.apply_all(repo)
    assert out["changed_fields"] == 0 and _attrs(lid)["dishwasher"] is True     # the $0 Apply agrees
    conn = db.connect()
    try:
        _per, mv, _at, model = photo_answers.readings(conn, lid)
    finally:
        conn.close()
    assert set(mv) == {kitchen, bath} and model == "gpt-5, gpt-5-mini"


# --------------------------------------------------------------------------- #
#  A version bump, said honestly (C5, C19, S4)                                 #
# --------------------------------------------------------------------------- #
def test_the_maker_page_says_older_version_fills_still_count(repo):
    _seed(repo)
    lid = _add(repo)
    (mid,) = _gallery(lid, 1)
    _reading(lid, mid, "gpt-5-mini", dishwasher=True, version="3")         # read only by an older version
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        df.apply_photo_evidence(conn, lid, _rollup([mid, mid]), engine=photo_answers.SURVIVOR, model="gpt-5-mini",
                                engine_version="3", read_at="2026-10-01T00:00:00")
        conn.commit()
        assert photo_answers.summary(conn)["older_version"] == 1
        est = photo_answers.estimate(conn)
    finally:
        conn.close()
    assert (est["stale"], est["stale_listings"], est["unread"]) == (1, 1, 0)
    assert photo_answers.apply_all(repo)["listings"] == 0                     # Apply leaves it as it is ...
    assert _attrs(lid)["dishwasher"] is True                                  # ... and the fill still counts
    with _client() as c:
        page = html.unescape(c.get("/develop/photo-answers", headers=HTML).text)
    assert "1 listing holds a photo record made by an older version" in page
    assert "The fields it filled keep their values and still count" in page
    assert "a field they already filled keeps its value and still counts" in page
    assert "needs a re-read migration first" in page
    assert "not used;" not in page
    assert "retracted on the next apply" not in (photo_answers.__doc__ or "")


# --------------------------------------------------------------------------- #
#  The paid read's profile write never loses a concurrent approval (C25, S5)   #
# --------------------------------------------------------------------------- #
def test_the_profile_write_never_overwrites_a_concurrent_approval(repo, monkeypatch):
    _seed(repo)
    lid, _ = _listing(repo)
    read_done, approved, errors = threading.Event(), threading.Event(), []
    real_json = vstore.json

    class SlowJson:                                   # the profile write pauses right after its read
        dumps = staticmethod(real_json.dumps)

        @staticmethod
        def loads(*a, **k):
            out = real_json.loads(*a, **k)
            if not read_done.is_set():
                read_done.set()
                approved.wait(0.5)                    # the approval gets its chance to land here
            return out

    def approve():
        read_done.wait(5)
        conn = db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")           # waits for the profile write's transaction
            df.confirm_photo_answer(conn, lid, "dishwasher", seen=df.reading_token(True))
            conn.commit()
        except Exception as exc:                      # surfaced below
            errors.append(exc)
            conn.rollback()
        finally:
            conn.close()
            approved.set()

    monkeypatch.setattr(vstore, "json", SlowJson)
    t = threading.Thread(target=approve)
    t.start()
    conn = db.connect()
    try:
        assert vstore.write_listing_profile(conn, lid, "an_engine", {"rooms": 1}) is True
    finally:
        conn.close()
    t.join(10)
    monkeypatch.setattr(vstore, "json", real_json)
    assert not errors
    a = _attrs(lid)
    assert a["derived"]["dishwasher"]["from"] == "human" and a["derived"]["dishwasher"]["via"] == "photos"
    assert a["vision_profile"]["an_engine"] == {"rooms": 1}               # both writes are there
    assert _status(lid, "dishwasher") == "locked"


def test_the_profile_write_skips_an_unreadable_attributes_cell(repo):
    _seed(repo)
    lid = _add(repo)
    conn = db.connect()
    try:
        conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", ("{not json", lid))
        conn.commit()
        assert vstore.write_listing_profile(conn, lid, "an_engine", {"rooms": 1}) is False
        assert conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0] == "{not json"
        assert not conn.in_transaction
        assert vstore.write_listing_profile(conn, 999999, "an_engine", {}) is False   # no such listing
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
#  A new walk-up limit re-checks D19 (C1, C24, C26)                            #
# --------------------------------------------------------------------------- #
def _prefs_form(repo, **extra):
    data = {}
    for p in repo.list_preferences():
        if p.active:
            data[f"active_{p.id}"] = "on"
        data[f"weight_{p.id}"] = str(p.weight)
    data.update(extra)
    return data


def test_preferences_reapply_photo_records_only_when_the_walkup_limit_changes(repo, monkeypatch):
    _seed(repo)
    repo.set_setting("walkup_floor_limit", 5)
    calls = []
    monkeypatch.setattr(df, "reapply_photo_records", lambda conn, log=True: calls.append(log) or [], raising=False)
    with _client() as c:
        c.post("/preferences", data=_prefs_form(repo, walkup_floor_limit="5"), follow_redirects=False)
        assert calls == []                                                   # unchanged: nothing re-applied
        c.post("/preferences", data=_prefs_form(repo, walkup_floor_limit="3"), follow_redirects=False)
        assert calls == [True]


def test_lowering_the_walkup_limit_holds_an_elevator_the_photos_filled(repo):
    """D19 follows the Preferences setting: at limit 5 a 3rd-floor elevator fills; lowering the limit
    to 3 re-applies the stored record ($0), so the elevator now waits for approval."""
    _seed(repo)
    repo.set_setting("walkup_floor_limit", 5)
    lid = _add(repo, floor=3)
    mids = _gallery(lid)
    _apply(repo, lid, _rollup(mids, proposals={"walkup_or_elevator": {
        "value": "elevator", "state": "fill", "reason": "an elevator in the building", "media_ids": [mids[2]],
        "cues": ["elevator doors in the lobby"]}}))
    assert _status(lid, "walkup_or_elevator") == "filled" and repo.get_listing(lid).walkup_or_elevator == "elevator"
    with _client() as c:
        r = c.post("/preferences", data=_prefs_form(repo, walkup_floor_limit="3"), follow_redirects=False)
        assert r.status_code == 303
        page = c.get(f"/listings/{lid}", headers=HTML).text
    assert repo.get_listing(lid).walkup_or_elevator in (None, "unknown")
    assert _status(lid, "walkup_or_elevator") == "held"
    assert "an elevator on a high or unknown floor needs your approval" in _row(page, "walkup_or_elevator")
