"""G19 S3 — Approve / Reject on every LLM reading of the listing page (§3.3, Q1–Q4, Q14–Q16).

Load-bearing (I6 / INV-1 / INV-2): a verdict is ONE appended ``decision_log`` event beside the
reading — the reading itself (a ``media_vision`` row, a G18 reading not used) is never touched, never
deleted, stays on the page (greyed when rejected), and Undo is one more appended event. Nothing a
verdict does reaches a score: the ``scores`` table, every listing's latest total and metrics, the
listing's attributes, the /top-picks page and /welcome are byte-identical before and after; the
scorer and recommender never name a verdict; only the web app imports the verdict modules. A rejected
photo reading leaves the coverage summary on the DETAIL page only. A verdict on a photo read again
since (a newer row) is stale and ignored; another listing's reading is refused; another site's POST
is refused. G18's buttons are now Approve / Reject (+ Unknown) with the same confirm / wrong.
"""
import json
import pathlib
import re

from starlette.testclient import TestClient

from nest import data_foundation as df, db, services
from nest.models import Listing
from nest.scoring import get_engine
from nest.vision import present, store as vstore, verdicts
from nest.vision.present import ENGINE
from nest.web import reviews
from test_g14 import _install_vision, _photo, _seed

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = {"accept": "text/html"}
STAIN = {"name": "water_stain", "basis": "observed", "confidence": 0.9, "cue": "brown ring on the ceiling"}
CRACK = {"name": "cracked tile", "basis": "inferred", "confidence": 0.7, "cue": "a line across the floor"}
RICH = "Rent stabilized lease. Bright and sunny. Pet friendly building. No elevator."


# --------------------------------------------------------------------------- #
#  Helpers                                                                     #
# --------------------------------------------------------------------------- #
def _client():
    from nest.web.app import app
    return TestClient(app)


def _add(repo, **kw):
    kw.setdefault("source", "streeteasy")
    kw.setdefault("rent", 2000.0)
    kw.setdefault("tenant_broker_fee", 0)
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


def _mv_ids(lid):
    """{media_id: newest media_vision id} for the production engine."""
    out = {}
    for row in _q("SELECT id, media_id FROM media_vision WHERE listing_id=? AND engine=? ORDER BY id", lid, ENGINE):
        out[row["media_id"]] = row["id"]
    return out


def _log_count():
    return _q("SELECT COUNT(*) FROM decision_log")[0][0]


def _events(lid, event):
    return [json.loads(r["payload"]) for r in _q(
        "SELECT payload FROM decision_log WHERE listing_id=? AND event_type=? ORDER BY id", lid, event)]


def _score_state():
    """Everything a verdict must leave alone: the scores table's size and newest id, and every
    listing's latest score row (total, blocked, breakdown, flags, metrics — as stored, byte for byte)."""
    head = tuple(_q("SELECT COUNT(*), MAX(id) FROM scores")[0])
    latest = {}
    for row in _q("SELECT * FROM scores ORDER BY id"):
        latest[row["listing_id"]] = (row["total"], row["blocked"], row["breakdown"], row["flags"], row["metrics"])
    return head, latest


def _world():
    """The listings' stored attributes and every media_vision row — none may change."""
    return ([tuple(r) for r in _q("SELECT id, attributes FROM listings ORDER BY id")],
            [tuple(r) for r in _q("SELECT * FROM media_vision ORDER BY id")])


def _rooms_listing(repo, **kw):
    """A scored listing with three read photos (kitchen, living room, bedroom); the bedroom photo
    carries an observed note."""
    lid = _add(repo, address=kw.pop("address", "12 Review St"), **kw)
    _install_vision(repo, lid, [_photo("kitchen", caption="a bright kitchen"),
                                _photo("living_room", caption="a sunny living room"),
                                _photo("bedroom", caption="a small bedroom", red=[STAIN])], available=3)
    return lid


def _post(c, lid, **data):
    return c.post(f"/listings/{lid}/review", data=data, follow_redirects=False)


def _section_of(page, idx):
    """The opening tag of the <section> enclosing position ``idx``."""
    s = page.rindex("<section", 0, idx)
    return page[s:page.index(">", s) + 1]


def _read_listing(repo):
    """A listing whose description was read (rules, $0), with an AI reading that was not used."""
    lid = _add(repo, notes=RICH)
    conn = db.connect()
    try:
        df.apply_listing_evidence(conn, lid)
        conn.commit()
    finally:
        conn.close()
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    return lid


def _add_not_used(lid, quote="<b>W/D</b> in unit"):
    conn = db.connect()
    try:
        a = json.loads(conn.execute("SELECT attributes FROM listings WHERE id=?", (lid,)).fetchone()[0])
        a["note_evidence"]["rejected"].append({"target": "laundry", "by": "llm", "reason": "quote not in the text",
                                               "quote": quote, "value": "in_unit", "status": "rejected"})
        conn.execute("UPDATE listings SET attributes=? WHERE id=?", (json.dumps(a), lid))
        conn.commit()
        return a["note_evidence"]["text_hash"]
    finally:
        conn.close()


def _hero(page):
    i = page.index("<h3>What the photos actually show</h3>")
    return page[i:page.index("</section>", i)]


def _welcome_state(c):
    html = c.get("/welcome", headers=HTML).text
    return re.findall(r'/listings/(\d+)', html), re.findall(r"You&#39;ll see inside: [^<]*|You'll see inside: [^<]*", html)


# --------------------------------------------------------------------------- #
#  Every verdict and every Undo: one record each, and nothing else moves         #
# --------------------------------------------------------------------------- #
def test_every_verdict_and_undo_appends_one_record_and_moves_no_score(repo):
    _seed(repo)
    others = [_add(repo, address=f"{i} Other St", neighborhood=chr(65 + i)) for i in range(3)]
    lid = _rooms_listing(repo, neighborhood="Z")
    with _client() as c:
        rid = _read_listing(repo)                               # the reading case: its own listing
        th = _add_not_used(rid)
        mvs = list(_mv_ids(lid).values())
        state, world = _score_state(), _world()
        eng = get_engine("weighted_rule_v0")
        prefs, settings = repo.list_preferences(active_only=True), repo.get_settings()
        before = {i: eng.score(repo.get_listing(i), prefs, settings) for i in others + [lid, rid]}
        reading = {"kind": "reading", "target": "laundry", "by": "llm", "quote": "<b>W/D</b> in unit",
                   "text_hash": th}
        top_before, welcome_before = c.get("/top-picks", headers=HTML).text, _welcome_state(c)
        steps = [
            (lid, {"kind": "vision_photo", "mv": mvs[0], "verdict": "approve"}, "vision_verdict"),
            (lid, {"kind": "vision_photo", "mv": mvs[0], "verdict": "clear"}, "vision_verdict"),
            (lid, {"kind": "vision_photo", "mv": mvs[2], "verdict": "reject"}, "vision_verdict"),
            (lid, {"kind": "vision_note", "mv": mvs[2], "note": "water stain", "verdict": "approve"}, "vision_verdict"),
            (lid, {"kind": "vision_note", "mv": mvs[2], "note": "water stain", "verdict": "reject"}, "vision_verdict"),
            (lid, {"kind": "vision_note", "mv": mvs[2], "note": "water stain", "verdict": "clear"}, "vision_verdict"),
            (lid, {"kind": "vision_photo", "mv": mvs[2], "verdict": "clear"}, "vision_verdict"),
            (rid, dict(reading, verdict="approve"), "reading_verdict"),
            (rid, dict(reading, verdict="reject"), "reading_verdict"),
            (rid, dict(reading, verdict="clear"), "reading_verdict"),
        ]
        for target, data, event in steps:
            n = _log_count()
            r = _post(c, target, **data)
            assert r.status_code == 303, (data, r.status_code)
            assert "?rv=" in r.headers["location"] and not r.headers["location"].endswith("-bad"), data
            assert _log_count() == n + 1, data                          # exactly ONE appended record
            last = _q("SELECT event_type, listing_id, payload FROM decision_log ORDER BY id DESC LIMIT 1")[0]
            assert last["event_type"] == event and last["listing_id"] == target
            assert json.loads(last["payload"])["verdict"] == data["verdict"]
            assert _score_state() == state, data                        # no score row, no total, no metric
            assert _world() == world, data                              # no attribute, no reading touched
        assert c.get("/top-picks", headers=HTML).text == top_before    # the picks: byte-identical
        assert _welcome_state(c) == welcome_before
    after = {i: eng.score(repo.get_listing(i), prefs, settings) for i in others + [lid, rid]}
    for i, b in before.items():                                         # INV-2: a re-score is identical
        assert after[i].total == b.total and after[i].metrics == b.metrics
        assert not any("verdict" in k or "vision" in k for k in after[i].metrics)
    assert not _q("SELECT 1 FROM decision_log WHERE event_type IN ('score', 'rescore', 'weight_change')")


def test_a_vision_verdict_keeps_the_readings_identity_and_a_copy(repo):
    _seed(repo)
    lid = _rooms_listing(repo)
    mid, mv = list(_mv_ids(lid).items())[2]
    with _client() as c:
        _post(c, lid, kind="vision_photo", mv=mv, verdict="reject")
        _post(c, lid, kind="vision_note", mv=mv, note="water stain", verdict="approve")
    photo, note = _events(lid, "vision_verdict")
    assert photo == dict(photo, media_id=mid, media_vision_id=mv, engine=ENGINE, model="gpt-5-mini",
                         unit="photo", note_key="", verdict="reject")
    assert photo["reading"] == {"room_type": "bedroom", "caption": "a small bedroom"} and photo["at"]
    assert note["unit"] == "note" and note["note_key"] == "water stain" and note["media_vision_id"] == mv
    assert note["reading"]["text"] == "water stain" and note["reading"]["observed"] is True
    assert note["reading"]["cue"] == "brown ring on the ceiling"
    with _client() as c:
        mem = c.get("/memory", headers=HTML)
    assert mem.status_code == 200 and "vision verdict" in mem.text   # shown on Memory (I3)


# --------------------------------------------------------------------------- #
#  The page: state lines, Undo, greyed but readable, Full-only anchors           #
# --------------------------------------------------------------------------- #
def test_the_page_shows_the_verdict_its_undo_and_greys_a_rejected_reading(repo):
    _seed(repo)
    lid = _rooms_listing(repo)
    mvs = list(_mv_ids(lid).values())
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        assert page.count('class="rv-form"') == 4                     # 3 photo readings + 1 note
        assert ">Approve</button>" in page and ">Reject</button>" in page
        r = _post(c, lid, kind="vision_photo", mv=mvs[1], verdict="reject")
        assert r.headers["location"] == f"/listings/{lid}?rv=vision-rejected#vr-{mvs[1]}"
        _post(c, lid, kind="vision_note", mv=mvs[2], note="water stain", verdict="approve")
        page = c.get(r.headers["location"].split("#")[0], headers=HTML).text
    fig = page[page.index(f'id="vr-{mvs[1]}"') - 40:]
    fig = fig[:fig.index("</figure>")]
    assert 'class="vr-item rv-rejected"' in fig
    assert "a sunny living room" in fig                                 # still readable (I6)
    assert re.search(r"Rejected by you on \d{4}-\d{2}-\d{2}", fig)
    assert 'name="verdict" value="clear"' in fig and ">Undo</button>" in fig
    assert 'class="rv-form"' not in fig                                 # judged: the pair gives way to Undo
    note = page[page.index('id="vn-%d-water-stain"' % mvs[2]):]
    note = note[:note.index("</li>")]
    assert re.search(r"Approved by you on \d{4}-\d{2}-\d{2}", note) and "rv-rejected" not in note
    assert "Rejected — recorded." in page and 'class="toast rv-toast rv-rejected"' in page
    # undo: the pair comes back, the grey goes
    with _client() as c:
        r = _post(c, lid, kind="vision_photo", mv=mvs[1], verdict="clear")
        assert r.headers["location"] == f"/listings/{lid}?rv=vision-cleared#vr-{mvs[1]}"
        page = c.get(f"/listings/{lid}", headers=HTML).text
    assert "rv-rejected" not in page and page.count('class="rv-form"') == 3


def test_every_review_control_and_anchor_sits_in_a_full_only_block(repo):
    _seed(repo)
    lid = _rooms_listing(repo)
    rid = _read_listing(repo)
    with _client() as c:
        _add_not_used(rid)
        pages = [c.get(f"/listings/{lid}", headers=HTML).text, c.get(f"/listings/{rid}", headers=HTML).text]
    for page in pages:
        for m in re.finditer(r'class="rv-form"|class="rv-state|id="(vr|vn|rd)-[^"]+"|id="not-used"|id="vision-reads"',
                             page):
            assert "data-full" in _section_of(page, m.start()), m.group(0)
    assert 'id="not-used"' in pages[1] and pages[1].count('class="rv-form"') >= 1
    # Simple never shows them: the view CSS hides every data-full block
    css = (ROOT / "nest" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    assert '.detail[data-view="simple"] [data-full]' in css


def test_g18_buttons_are_approve_reject_unknown_with_the_same_verdicts(repo):
    _seed(repo)
    rid = _read_listing(repo)
    with _client() as c:
        page = c.get(f"/listings/{rid}", headers=HTML).text
    form = page[page.index('class="fact-fix"'):]
    form = form[:form.index("</form>")]
    assert re.search(r'value="confirm" title="Approve[^"]*">Approve</button>', form)
    assert re.search(r'value="wrong"\s+title="Reject[^"]*">Reject</button>', form)
    assert 'value="unknown"' in form and ">Unknown</button>" in form
    assert ">Yes</button>" not in page and ">No</button>" not in page


# --------------------------------------------------------------------------- #
#  Stale, foreign, malformed and cross-site verdicts                            #
# --------------------------------------------------------------------------- #
def test_a_verdict_on_a_photo_read_again_since_is_stale_and_ignored(repo):
    _seed(repo)
    lid = _rooms_listing(repo)
    mid, old = list(_mv_ids(lid).items())[2]
    with _client() as c:
        _post(c, lid, kind="vision_photo", mv=old, verdict="reject")
        page = c.get(f"/listings/{lid}", headers=HTML).text
        assert "1 photo reading rejected by you" in page
        conn = db.connect()                                             # the photo is read again: a NEW row
        vstore.write_vision(conn, mid, lid, ENGINE, "gpt-5", "h-again", _photo("bedroom", caption="re-read"),
                            engine_version="2")
        conn.close()
        new = _mv_ids(lid)[mid]
        assert new != old
        conn = db.connect()
        try:
            assert verdicts.current_verdicts(conn, lid) == {}           # the old verdict no longer applies
        finally:
            conn.close()
        page = c.get(f"/listings/{lid}", headers=HTML).text
        assert "rejected by you" not in page and "Rejected by you" not in page
        assert f'id="vr-{new}"' in page and f'id="vr-{old}"' not in page
        n = _log_count()
        r = _post(c, lid, kind="vision_photo", mv=old, verdict="clear")  # the page was older than the re-read
        assert r.headers["location"] == f"/listings/{lid}?rv=vision-stale#vision-reads"
        assert _log_count() == n
        page = c.get(r.headers["location"].split("#")[0], headers=HTML).text
    assert "This reading changed since the page was loaded" in page
    assert len(_events(lid, "vision_verdict")) == 1                      # the old record is kept (I6)


def test_another_listings_reading_and_malformed_verdicts_are_refused(repo):
    _seed(repo)
    a = _rooms_listing(repo, address="1 A St")
    b = _rooms_listing(repo, address="2 B St")
    u = _add(repo, address="3 Unread St")
    _install_vision(repo, u, [_photo("kitchen"), _photo("blurred", status="raw_only")], available=2)
    mv_a = list(_mv_ids(a).values())
    mv_b = list(_mv_ids(b).values())
    raw = _q("SELECT id FROM media_vision WHERE listing_id=? AND parse_status='raw_only'", u)[0][0]
    conn = db.connect()                     # another engine's reading of A's photo (never on the page)
    try:
        other_engine = conn.execute(
            "INSERT INTO media_vision (media_id, listing_id, engine, model, content_hash, room_type, caption, "
            "features_json, parse_status, analyzed_at, created_at) SELECT media_id, listing_id, 'vision_atlas_v1', "
            "model, 'hx', room_type, caption, features_json, parse_status, analyzed_at, created_at "
            "FROM media_vision WHERE id=?", (mv_a[0],)).lastrowid
        conn.commit()
    finally:
        conn.close()
    with _client() as c:
        n = _log_count()                                                # (after the start-up passes)
        cases = [
            (a, {"kind": "vision_photo", "mv": mv_b[0], "verdict": "reject"}, "vision-gone"),   # B's reading
            (a, {"kind": "vision_photo", "mv": 999999, "verdict": "reject"}, "vision-gone"),
            (u, {"kind": "vision_photo", "mv": raw, "verdict": "approve"}, "vision-bad"),       # nothing was read
            (a, {"kind": "vision_photo", "mv": mv_a[0], "verdict": "maybe"}, "vision-bad"),
            (a, {"kind": "vision_photo", "mv": "x", "verdict": "approve"}, "vision-bad"),
            (a, {"kind": "vision_photo", "mv": mv_a[2], "note": "water stain", "verdict": "approve"}, "vision-bad"),
            (a, {"kind": "vision_note", "mv": mv_a[0], "note": "water stain", "verdict": "approve"}, "vision-bad"),
            (a, {"kind": "reading", "target": "laundry", "by": "llm", "quote": "x", "text_hash": "nope",
                 "verdict": "approve"}, "reading-stale"),
        ]
        for lid, data, key in cases:
            r = _post(c, lid, **data)
            assert r.status_code == 303 and f"?rv={key}#" in r.headers["location"], (data, r.headers["location"])
        # not the production engine's reading: never shown on the page, so never judged here
        assert "vision-gone" in _post(c, a, kind="vision_photo", mv=other_engine,
                                      verdict="approve").headers["location"]
        assert _post(c, a, kind="nonsense", verdict="approve").headers["location"] == f"/listings/{a}"
        assert _post(c, 999999, kind="vision_photo", mv=mv_a[0], verdict="approve").status_code == 303
    assert _log_count() == n                                            # nothing was recorded


def test_a_cross_site_or_stale_dataset_review_is_refused(repo):
    _seed(repo)
    lid = _rooms_listing(repo)
    mv = list(_mv_ids(lid).values())[0]
    data = {"kind": "vision_photo", "mv": mv, "verdict": "reject"}
    with _client() as c:
        n = _log_count()                                                # (after the start-up passes)
        assert c.post(f"/listings/{lid}/review", data=data,
                      headers={"sec-fetch-site": "cross-site"}).status_code == 403
        assert c.post(f"/listings/{lid}/review", data=data,
                      headers={"origin": "https://evil.example"}).status_code == 403
        r = c.post(f"/listings/{lid}/review?_ds=some-other-dataset", data=data,
                   headers={"accept": "application/json"})
        assert r.status_code == 409                                     # the G17 stamp check
    assert _log_count() == n


def test_the_review_route_is_public_dataset_stamped_and_follows_no_next(repo):
    from nest.web import auth
    from nest.web.app import _DATASET_EXEMPT
    assert auth.ROUTE_POLICY[("POST", "/listings/{listing_id}/review")] == auth.PUBLIC
    assert auth.classify("POST", "/listings/1/review") == auth.PUBLIC
    assert "/listings/{listing_id}/review" not in _DATASET_EXEMPT
    _seed(repo)
    lid = _rooms_listing(repo)
    mv = list(_mv_ids(lid).values())[0]
    with _client() as c:
        r = _post(c, lid, kind="vision_photo", mv=mv, verdict="approve", next="https://evil.example/")
    assert r.headers["location"].startswith(f"/listings/{lid}?rv=vision-approved#")


# --------------------------------------------------------------------------- #
#  The coverage summary: rejected readings leave it — on the detail page only    #
# --------------------------------------------------------------------------- #
def test_a_rejected_photo_reading_leaves_the_summary_on_the_detail_page_only(repo):
    _seed(repo)
    for i in range(3):                                                  # other picks rank around it
        _add(repo, address=f"{i} Pick St", neighborhood=chr(65 + i))
    lid = _rooms_listing(repo, neighborhood="Q")
    mvs = _mv_ids(lid)
    bedroom = list(mvs.values())[2]
    conn = db.connect()
    try:
        view_before = present.listing_view(conn, repo.get_listing(lid))
        teaser_before = present.welcome_note(conn, repo.get_listing(lid))
    finally:
        conn.close()
    with _client() as c:
        hero = _hero(c.get(f"/listings/{lid}", headers=HTML).text)
        assert "<b>kitchen · living room · bedroom</b>" in hero and "rejected by you" not in hero
        top_before, welcome_before = c.get("/top-picks", headers=HTML).text, _welcome_state(c)
        assert "bedroom" in top_before
        _post(c, lid, kind="vision_photo", mv=bedroom, verdict="reject")
        hero = _hero(c.get(f"/listings/{lid}", headers=HTML).text)
        top_after, welcome_after = c.get("/top-picks", headers=HTML).text, _welcome_state(c)
    assert "<b>kitchen · living room</b>" in hero
    assert "Not clearly shown in the photos we read: bathroom · bedroom." in hero
    assert "1 photo reading rejected by you" in hero
    assert "Read 3 of 3 gallery photos" in hero                         # it was still read: provenance stands
    assert top_after == top_before                                      # Top Picks: byte-identical
    assert welcome_after == welcome_before
    conn = db.connect()
    try:
        assert present.listing_view(conn, repo.get_listing(lid)) == view_before   # the shared view: unchanged
        assert present.welcome_note(conn, repo.get_listing(lid)) == teaser_before
        assert present.card_view(repo.get_listing(lid))["rooms_shown"] == ["kitchen", "living room", "bedroom"]
    finally:
        conn.close()


def test_a_rejection_can_make_the_marker_speak_on_the_detail_page(repo):
    _seed(repo)
    lid = _add(repo, address="Thin St")
    _install_vision(repo, lid, [_photo("kitchen"), _photo("bedroom"), _photo("exterior"), _photo("view"),
                                _photo("exterior")], available=5)
    conn = db.connect()
    try:
        assert present.listing_view(conn, repo.get_listing(lid))["marker"] is None   # two rooms placed
    finally:
        conn.close()
    bedroom = list(_mv_ids(lid).values())[1]
    with _client() as c:
        _post(c, lid, kind="vision_photo", mv=bedroom, verdict="reject")
        hero = _hero(c.get(f"/listings/{lid}", headers=HTML).text)
    assert "we could clearly place only one room inside the unit (the kitchen)" in hero
    conn = db.connect()
    try:
        assert present.listing_view(conn, repo.get_listing(lid))["marker"] is None   # elsewhere: unchanged
    finally:
        conn.close()


def test_the_recomputed_summary_equals_present_when_nothing_is_rejected(repo):
    shapes = [
        ([_photo("kitchen"), _photo("living_room"), _photo("blurred", status="raw_only")], 3),
        ([_photo("kitchen"), _photo("exterior"), _photo("view"), _photo("exterior"), _photo("view")], 5),
        ([_photo("other"), _photo("exterior"), _photo("view"), _photo("exterior")], 4),
        ([_photo("kitchen"), _photo("other"), _photo("other"), _photo("other"), _photo("other")], 5),
        ([_photo("kitchen"), _photo("bathroom"), _photo("bedroom"), _photo("living_room")], 9),
    ]
    for i, (per, avail) in enumerate(shapes):
        l = Listing(address=f"S{i}", rent=2000)
        l.id = repo.add_listing(l)
        _install_vision(repo, l.id, per, available=avail)
        conn = db.connect()
        try:
            view = present.listing_view(conn, repo.get_listing(l.id))
            snapshot = json.dumps(view, sort_keys=True)
            out = verdicts.apply_verdicts(conn, repo.get_listing(l.id), view)
            kept = [r for r in verdicts._newest(verdicts._rows(conn, l.id)).values()
                    if r["parse_status"] == "analyzed"]
            summary = verdicts._summary(kept, view)
        finally:
            conn.close()
        assert json.dumps(view, sort_keys=True) == snapshot             # the view passed in is not changed
        for k, v in summary.items():
            assert view[k] == v, (i, k)
            assert out[k] == v, (i, k)
        assert out["rejected_by_you"] == 0


def test_notes_are_keyed_by_the_occurrence_the_page_shows(repo):
    _seed(repo)
    lid = _add(repo, address="Notes St")
    _install_vision(repo, lid, [_photo("kitchen", red=[STAIN, CRACK]), _photo("bathroom", red=[STAIN])],
                    available=2)
    first, second = list(_mv_ids(lid).values())
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        assert page.count("<b>water stain</b>") == 1                    # deduped across the photos
        assert f'id="vn-{first}-water-stain"' in page and f'id="vn-{first}-cracked-tile"' in page
        assert f'name="mv" value="{first}"' in page
        # a verdict on the hidden occurrence (the 2nd photo) is recorded but is not the shown note's
        r = _post(c, lid, kind="vision_note", mv=second, note="water stain", verdict="reject")
        assert "?rv=vision-rejected#" in r.headers["location"]
        page = c.get(f"/listings/{lid}", headers=HTML).text
        note = page[page.index(f'id="vn-{first}-water-stain"'):]
        assert "Rejected by you" not in note[:note.index("</li>")]
        _post(c, lid, kind="vision_note", mv=first, note="water stain", verdict="reject")
        page = c.get(f"/listings/{lid}", headers=HTML).text
    note = page[page.rindex("<li", 0, page.index(f'id="vn-{first}-water-stain"')):]
    note = note[:note.index("</li>")]
    assert "rv-rejected" in note and "Rejected by you" in note and "<b>water stain</b>" in note
    crack = page[page.index(f'id="vn-{first}-cracked-tile"'):]
    assert "Rejected by you" not in crack[:crack.index("</li>")]       # one note, not the photo's others


def _flag(name, basis="observed"):
    return {"name": name, "basis": basis, "confidence": 0.9, "cue": "seen in the photo"}


def test_every_photo_note_past_the_first_six_has_its_control_in_a_closed_fold(repo):
    """S6 (S5-2, Q2): the page shows six photo notes; the rest used to be a bare "+ N more notes,
    deduped" line with no control (86 of 115 vision listings). Now each of them is listed — keyed by
    its shown occurrence, deduped the same way — inside a closed fold, each with Approve / Reject."""
    _seed(repo)
    lid = _add(repo, address="Many Notes St")
    a = [_flag(n) for n in ("water stain", "cracked tile", "peeling paint", "old radiator", "dim light")]
    b = [_flag(n) for n in ("dim light", "low ceiling", "virtual staging", "worn floor", "no window")]
    _install_vision(repo, lid, [_photo("kitchen", red=a), _photo("bedroom", red=b)], available=2)
    first, second = list(_mv_ids(lid).values())
    conn = db.connect()
    try:
        view = present.listing_view(conn, repo.get_listing(lid))
        out = verdicts.apply_verdicts(conn, repo.get_listing(lid), view)
        every = present._photo_notes([r for r in vstore.list_listing_vision(conn, lid, ENGINE)], cap=10 ** 6)["items"]
    finally:
        conn.close()
    assert view["notes"]["more"] == 3 and "more_items" not in view["notes"]          # present's view: unchanged
    assert [n["text"] for n in out["notes"]["items"] + out["notes"]["more_items"]] == [n["text"] for n in every]
    extra = out["notes"]["more_items"]
    assert [(n["key"], n["mv_id"]) for n in extra] == [("virtual staging", second), ("worn floor", second),
                                                       ("no window", second)]
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        fold = page[page.index('<details class="fold vn-fold"'):]
        fold = fold[:fold.index("</details>")]
        assert fold.startswith('<details class="fold vn-fold"><summary>+ 3 more notes</summary>')   # closed
        assert fold.count('class="rv-form"') == 3 and fold.count('name="kind" value="vision_note"') == 3
        for n in extra:
            assert f'id="vn-{second}-{n["key"].replace(" ", "-")}"' in fold and f'value="{n["key"]}"' in fold
        assert "deduped" not in page                                     # no dead-end count line
        assert page.count('name="kind" value="vision_note"') == 9         # every note: 6 shown + 3 folded
        assert "data-full" in _section_of(page, page.index('<details class="fold vn-fold"'))
        state, world, n = _score_state(), _world(), _log_count()
        r = _post(c, lid, kind="vision_note", mv=second, note="virtual staging", verdict="reject")
        assert r.headers["location"] == f"/listings/{lid}?rv=vision-rejected#vn-{second}-virtual-staging"
        assert _log_count() == n + 1 and _score_state() == state and _world() == world
        page = c.get(r.headers["location"].split("#")[0], headers=HTML).text
    fold = page[page.index('<details class="fold vn-fold"'):]
    fold = fold[:fold.index("</details>")]
    assert fold.startswith('<details class="fold vn-fold" open>')       # the review lands inside it, open
    li = fold[fold.rindex("<li", 0, fold.index(f'id="vn-{second}-virtual-staging"')):]
    li = li[:li.index("</li>")]
    assert "rv-rejected" in li and "Rejected by you on" in li and "<b>virtual staging</b>" in li
    assert ">Undo</button>" in li and fold.count('class="rv-form"') == 2


# --------------------------------------------------------------------------- #
#  G18 readings not used: a record-only verdict                                 #
# --------------------------------------------------------------------------- #
def test_a_reading_not_used_takes_a_record_only_verdict(repo):
    _seed(repo)
    rid = _read_listing(repo)
    with _client() as c:
        th = _add_not_used(rid)
        world, state = _world(), _score_state()
        page = c.get(f"/listings/{rid}", headers=HTML).text
        fold = page[page.index('id="not-used"'):]
        fold = fold[:fold.index("</details>")]
        assert 'value="&lt;b&gt;W/D&lt;/b&gt; in unit"' in fold and "<b>W/D</b>" not in fold   # escaped
        assert f'name="text_hash" value="{th}"' in fold and 'value="reading"' in fold
        r = _post(c, rid, kind="reading", target="laundry", by="llm", quote="<b>W/D</b> in unit",
                  text_hash=th, verdict="approve")
        ident = reviews.identity("laundry", "llm", "<b>W/D</b> in unit", th)
        assert r.headers["location"] == f"/listings/{rid}?rv=reading-approved#{reviews.anchor(ident)}"
        page = c.get(r.headers["location"].split("#")[0], headers=HTML).text
        assert _world() == world and _score_state() == state           # no field, no score
    ev = _events(rid, "reading_verdict")
    assert len(ev) == 1 and ev[0]["target"] == "laundry" and ev[0]["by"] == "llm"
    assert ev[0]["quote"] == "<b>W/D</b> in unit" and ev[0]["text_hash"] == th and ev[0]["verdict"] == "approve"
    assert ev[0]["reading"]["value"] == "in_unit"
    assert '<details class="fold fact-rejected" id="not-used" open>' in page   # back at the open list
    assert "Approved — recorded." in page
    item = page[page.index(f'id="{reviews.anchor(ident)}"'):]
    assert re.search(r"Approved by you on \d{4}-\d{2}-\d{2}", item[:item.index("</li>")])


def test_a_reading_verdict_on_an_older_description_is_stale(repo):
    _seed(repo)
    rid = _read_listing(repo)
    with _client() as c:
        th = _add_not_used(rid, quote="line one\nline two")
        data = dict(kind="reading", target="laundry", by="llm", quote="line one\r\nline two", text_hash=th)
        assert "?rv=reading-rejected#" in _post(c, rid, verdict="reject", **data).headers["location"]  # CRLF ok
        conn = db.connect()                                             # the description is read again
        try:
            a = json.loads(conn.execute("SELECT attributes FROM listings WHERE id=?", (rid,)).fetchone()[0])
            a["note_evidence"]["text_hash"] = "a-newer-text"
            conn.execute("UPDATE listings SET attributes=? WHERE id=?", (json.dumps(a), rid))
            conn.commit()
        finally:
            conn.close()
        page = c.get(f"/listings/{rid}", headers=HTML).text
        fold = page[page.index('id="not-used"'):]
        assert "Rejected by you" not in fold[:fold.index("</details>")]   # the old verdict does not apply
        n = _log_count()
        r = _post(c, rid, verdict="clear", **data)
        assert r.headers["location"] == f"/listings/{rid}?rv=reading-stale#not-used"
        assert _log_count() == n


# --------------------------------------------------------------------------- #
#  The red line in the source                                                   #
# --------------------------------------------------------------------------- #
def test_the_scorer_and_recommender_never_name_a_verdict():
    files = [ROOT / "nest" / "recommend.py"] + sorted((ROOT / "nest" / "scoring").glob("*.py"))
    for f in files:
        low = f.read_text(encoding="utf-8").lower()
        for word in ("vision_verdict", "reading_verdict", "verdicts", "reviews"):
            assert word not in low, (f.name, word)


def test_only_the_web_app_imports_the_verdict_modules():
    pat = re.compile(r"^\s*(from|import)\s.*\b(verdicts|reviews)\b", re.M)
    users = sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "nest").rglob("*.py")
                   if pat.search(p.read_text(encoding="utf-8")))
    assert users == ["nest/web/app.py"]
    for path in (ROOT / "nest" / "vision" / "verdicts.py", ROOT / "nest" / "web" / "reviews.py"):
        src = path.read_text(encoding="utf-8")                          # they reach no scorer, no writer of fields
        assert not re.search(r"^\s*(from|import)\s.*(scoring|recommend|data_foundation|services|feedback)",
                             src, re.M), path.name


# --------------------------------------------------------------------------- #
#  Q20: Simple hides the photo read, but one line points at its notes (I2)      #
# --------------------------------------------------------------------------- #
def test_simple_shows_one_line_about_the_photo_notes_and_drops_a_rejected_one(repo):
    _seed(repo)
    lid = _rooms_listing(repo)
    mv = _mv_ids(lid)
    with _client() as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        i = page.index('class="photo-hint"')
        line = page[page.rindex("<p", 0, i):page.index("</p>", i)]
        assert "data-simple" in line                       # Simple only; Full has the notes themselves
        assert "1 note from our photo read" in line and "e.g. water stain" in line
        assert 'href="#vision-reads"' in line              # a Full-only anchor: opens Full for this visit
        bedroom = sorted(mv.values())[-1]
        _post(c, lid, kind="vision_note", mv=bedroom, note="water stain", verdict="reject")
        assert 'class="photo-hint"' not in c.get(f"/listings/{lid}", headers=HTML).text


def test_no_photo_notes_no_line(repo):
    _seed(repo)
    plain = _add(repo, address="1 Plain St")
    calm = _add(repo, address="2 Calm St")
    _install_vision(repo, calm, [_photo("kitchen", caption="a kitchen")], available=1)
    with _client() as c:
        for lid in (plain, calm):
            assert 'class="photo-hint"' not in c.get(f"/listings/{lid}", headers=HTML).text


def test_the_hint_names_an_observed_note_first():
    view = {"notes": {"items": [{"text": "possible mold", "observed": False}],
                      "more_items": [{"text": "virtual staging", "observed": True},
                                     {"text": "cracked tile", "observed": True,
                                      "verdict": {"verdict": "reject"}}]}}
    assert verdicts.simple_hint(view) == {"count": 2, "example": "virtual staging"}
    assert verdicts.simple_hint(None) is None and verdicts.simple_hint({"notes": None}) is None
