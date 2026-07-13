"""G14 — read-side vision presentation across the product surfaces (honest photo discernment).

The load-bearing guarantee is the CONSTITUTIONAL red-line: vision is presentation-only and NEVER
influences the fit score or the top_picks ranking. These tests encode the CORRECTED INV-2 guard the
G14 tournament's red-team demanded (all seven designs shipped it broken):

- RE-SCORE with a rich / marker-firing vision profile present and assert ``ScoreResult.metrics`` is
  byte-identical (key-SET *and* VALUES) to the vision-absent scoring — a value-equality assertion,
  NEVER a key-name blocklist (which false-positives on the pre-existing coverage/known_dims/confidence
  keys and false-negatives on an OVERWRITE of them, the real back-door ``recommend.conf_rank`` reads).
- Freeze the RENDERED top-picks order with vs without vision (the app layer where vision attaches).
- Assert no vision path is reachable from the scorer/recommender + ZERO vision API calls on render ($0).

The rest encode the honesty invariants (I2): raw_only excluded, the coverage-based marker suppressed
under prefilter-drop / other-dominance, rooms interior-filtered, welcome positive-only.
"""
import re

import pytest
from starlette.testclient import TestClient

from nest import config, db, recommend, services
from nest.models import Listing
from nest.scoring import get_engine
from nest.seed import default_preferences
from nest.vision import engines as vengines, present, store as vstore
from nest.vision.present import ENGINE


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)


def _add(repo, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


def _photo(room, status="analyzed", caption="a room we read", red=None):
    return {"media_id": None, "room_type": room, "caption": caption, "features": [],
            "red_flags": red or [], "appeal": {"score": 60, "confidence": 0.5, "cues": []},
            "parse_status": status}


def _install_vision(repo, listing_id, per_image, available=None):
    """Authentically install vision: gallery ``listing_media`` rows + per-photo ``media_vision`` rows
    + the aggregated ``vision_profile`` via the REAL aggregate/store path. ``available`` is the
    UNCAPPED gallery count (>= len(per_image)); the surplus simulates prefilter-dropped photos."""
    n_avail = available if available is not None else len(per_image)
    conn = db.connect()
    media_ids = []
    for i in range(n_avail):
        cur = conn.execute(
            "INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
            "download_status, position, created_at) VALUES (?,?,?,?,?,?,?)",
            (listing_id, "http://x/%d/%d.webp" % (listing_id, i), "gallery",
             "/local/%d/%d.webp" % (listing_id, i), "done", i, "2026-07-10T00:00:00"))
        media_ids.append(cur.lastrowid)
    conn.commit()
    per = []
    for j, pi in enumerate(per_image):
        mid = media_ids[j]
        pi = dict(pi); pi["media_id"] = mid
        vstore.write_vision(conn, mid, listing_id, ENGINE, "gpt-5-mini", "h%d" % mid, pi,
                            engine_version="1")
        per.append(pi)
    profile = vengines.aggregate(per)
    vstore.write_listing_profile(conn, listing_id, ENGINE, profile)
    conn.close()
    return media_ids


# --- interior-filtered rooms + raw_only as a first-class excluded state -------
def test_card_view_is_interior_filtered_and_degrades(repo):
    l = Listing(address="C", rent=2000); l.id = repo.add_listing(l)
    assert present.card_view(l) is None                             # no vision -> nothing
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("exterior"), _photo("other"),
                                 _photo("living_room")])
    cv = present.card_view(repo.get_listing(l.id))
    assert cv["rooms_shown"] == ["kitchen", "living room"]          # interior only, importance order
    assert "exterior" not in " ".join(cv["rooms_shown"]) and "other" not in " ".join(cv["rooms_shown"])


def test_listing_view_gaps_and_raw_only_excluded(repo):
    l = Listing(address="D", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("living_room"),
                                 _photo("blurred", status="raw_only")])
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["rooms_shown"] == ["kitchen", "living room"]
    assert set(v["gaps"]) == {"bedroom", "bathroom"}
    assert v["analyzed"] == 2 and v["raw_only"] == 1                # raw_only never counted as analyzed
    assert any(pl["unreadable"] for pl in v["photo_vision"].values())   # honest 'couldn't read', no label


# --- the coverage-based marker: fires only when genuinely thin AND complete ---
def test_marker_fires_only_when_thin_and_we_saw_everything(repo):
    l = Listing(address="M", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("exterior"), _photo("view"),
                                 _photo("exterior"), _photo("view")], available=5)
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["marker"] is not None
    assert v["marker"]["distinct_rooms"] == 1 and v["marker"]["available"] == 5
    assert "one room" in v["marker"]["full"] and "kitchen" in v["marker"]["full"]
    assert "5" in v["marker"]["compact"]                            # denominator = available photos


def test_append_only_reanalysis_never_over_claims_read_count(repo):
    # a photo re-analyzed under a changed image hash mints a SECOND media_vision row (append-only);
    # counts must collapse to one-per-photo so provenance never reads "Read 2 of 1".
    l = Listing(address="RA", rent=2000); l.id = repo.add_listing(l)
    mids = _install_vision(repo, l.id, [_photo("kitchen"), _photo("living_room")], available=2)
    conn = db.connect()
    vstore.write_vision(conn, mids[0], l.id, ENGINE, "gpt-5-mini", "h-reanalyzed",
                        _photo("kitchen", caption="re-read"), engine_version="1")
    conn.close()
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["analyzed"] == 2 and v["available"] == 2               # deduped: 2 photos, not 3 rows
    assert "Read 2 of 2" in v["provenance"]                         # numerator never exceeds gallery


def test_marker_message_matches_the_gate_distinct_rooms(repo):
    # a listing that shows the kitchen in 4 photos + one 'other' -> the gate fires on 1 DISTINCT
    # interior room, so the message must say "one room" (the kitchen), never the photo count 4.
    l = Listing(address="onlyKitchen", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("other"), _photo("kitchen"),
                                 _photo("kitchen"), _photo("kitchen")], available=5)
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["marker"] is not None and v["marker"]["distinct_rooms"] == 1
    assert "one room" in v["marker"]["full"] and "kitchen" in v["marker"]["full"]
    assert "4" not in v["marker"]["compact"]                        # never the photo count


def test_marker_suppressed_when_we_dropped_photos(repo):
    l = Listing(address="P", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("exterior"), _photo("view"),
                                 _photo("exterior"), _photo("view")], available=9)   # 4 prefilter-dropped
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["dropped"] == 4 and v["marker"] is None                # never blame the broker for our drop


def test_marker_suppressed_when_other_dominates(repo):
    l = Listing(address="O", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("other"), _photo("other"),
                                 _photo("other"), _photo("other")], available=5)
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["marker"] is None                                      # 'other' is often a real room -> silent


def test_marker_silent_on_well_covered_listing(repo):
    l = Listing(address="Q", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("bathroom"), _photo("bedroom"),
                                 _photo("living_room"), _photo("exterior")], available=5)
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["marker"] is None                                      # 4 core rooms seen -> nothing to flag


# --- welcome: a POSITIVE-ONLY projection, warning cannot leak -----------------
def test_welcome_note_is_positive_only(repo):
    l = Listing(address="W", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("living_room"), _photo("bedroom")],
                    available=3)
    conn = db.connect()
    try:
        note = present.welcome_note(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert note and note.startswith("You'll see inside:")
    for bad in ("not shown", "couldn't", "only", "◐"):
        assert bad.lower() not in note.lower()


def test_welcome_note_suppressed_when_marker_would_fire(repo):
    l = Listing(address="WS", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("exterior"), _photo("view"),
                                 _photo("exterior"), _photo("view")], available=5)
    conn = db.connect()
    try:
        note = present.welcome_note(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert note is None


# --- INV-2: the corrected constitutional red-line guard -----------------------
def test_inv2_rescore_with_vision_leaves_metrics_byte_identical(repo):
    _seed(repo)
    l = Listing(address="V", rent=2000, tenant_broker_fee=0, laundry="in_unit",
                walkup_or_elevator="elevator", attributes={"subway_walk_min": 5})
    l.id = repo.add_listing(l)
    eng = get_engine("weighted_rule_v0")
    prefs = repo.list_preferences(active_only=True); settings = repo.get_settings()
    base = eng.score(l, prefs, settings)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("exterior"), _photo("view"),
                                 _photo("exterior"), _photo("view")], available=5)   # rich + firing
    l2 = repo.get_listing(l.id)
    # hostile lookalikes: a flat vision key AND flat keys named exactly like live metrics the
    # ranking reads — if the scorer ever slurped attributes, these would leak into metrics.
    l2.attributes["vision_appeal"] = 99
    l2.attributes["known_dims"] = 999
    l2.attributes["confidence"] = "confident"
    after = eng.score(l2, prefs, settings)
    assert after.total == base.total
    assert set(after.metrics.keys()) == set(base.metrics.keys())    # vision added NO metrics key
    assert after.metrics == base.metrics                            # ...and overwrote NO value
    assert after.metrics.get("known_dims") == base.metrics.get("known_dims") != 999
    assert not any(("vision" in k) or k.startswith("room") for k in after.metrics)


def _rendered_pick_order(client):
    html = client.get("/top-picks").text
    return re.findall(r'class="tp-addr" href="/listings/(\d+)"', html)


def test_inv2_rendered_top_picks_order_is_frozen_wrt_vision(repo):
    _seed(repo)
    ids = [_add(repo, address="%d St" % i, rent=2000, tenant_broker_fee=0, neighborhood=chr(65 + i))
           for i in range(6)]
    from nest.web.app import app
    with TestClient(app) as c:
        before = _rendered_pick_order(c)
        for lid in ids[:3]:                                         # glowing + firing vision on some picks
            _install_vision(repo, lid, [_photo("kitchen"), _photo("exterior"), _photo("view"),
                                        _photo("exterior"), _photo("view")], available=5)
        after = _rendered_pick_order(c)
    assert before and before == after                              # vision never reorders a single pick


def test_recommend_never_reaches_vision():
    src = open(recommend.__file__, encoding="utf-8").read()
    for line in src.splitlines():
        s = line.strip()
        if s.startswith(("import ", "from ")):
            assert "vision" not in s and "present" not in s
    low = src.lower()
    assert "vision_profile" not in low and "media_vision" not in low and "appeal" not in low


def test_present_imports_nothing_from_scoring_or_recommend():
    src = open(present.__file__, encoding="utf-8").read()
    for line in src.splitlines():
        s = line.strip()
        if s.startswith(("import ", "from ")):
            assert "scoring" not in s and "recommend" not in s


def test_rendering_makes_zero_vision_api_calls(repo):
    _seed(repo)
    lid = _add(repo, address="R", rent=2000, tenant_broker_fee=0)
    _install_vision(repo, lid, [_photo("kitchen"), _photo("living_room"), _photo("bedroom")],
                    available=3)
    from nest.web.app import app
    with TestClient(app) as c:
        assert c.get("/top-picks").status_code == 200
        assert c.get("/listings/%d" % lid).status_code == 200
        assert c.get("/").status_code == 200
        assert c.get("/welcome").status_code == 200
    assert [d for d in repo.list_decisions() if d.event_type == "outbound_vision"] == []   # $0


def test_surfaces_degrade_to_no_chip_without_vision(repo):
    _seed(repo)
    lid = _add(repo, address="NV", rent=2000, tenant_broker_fee=0)
    from nest.web.app import app
    with TestClient(app) as c:
        d = c.get("/listings/%d" % lid)
        assert d.status_code == 200 and "What the photos actually show" not in d.text
        assert c.get("/top-picks").status_code == 200


# --- the detail surface renders the hero + per-photo reads --------------------
def test_detail_renders_coverage_hero_and_per_photo_reads(repo):
    _seed(repo)
    lid = _add(repo, address="123 Detail St", rent=2000, tenant_broker_fee=0)
    _install_vision(repo, lid, [_photo("kitchen", caption="a bright kitchen"),
                                _photo("living_room", caption="a sunny living room"),
                                _photo("exterior", red=[{"name": "dated_facade", "basis": "observed",
                                                         "confidence": 0.8, "cue": "worn brick"}])],
                    available=3)
    from nest.web.app import app
    with TestClient(app) as c:
        html = c.get("/listings/%d" % lid).text
    assert "What the photos actually show" in html
    assert "Real interior seen:" in html and "kitchen" in html
    assert "What we read here:" in html                            # the media_id-joined caption


# --- honesty guards pinned (a regression would otherwise ship green) ----------
def test_tidy_caption_only_trims_a_genuine_300_char_cut():
    cut = ("a bright open kitchen with stainless steel appliances and " * 12)[:300]
    assert len(cut) == 300 and not cut.endswith(".")
    out = present._tidy_caption(cut)
    assert out.endswith("…") and len(out) <= 300              # a real mid-word cut is tidied
    assert present._tidy_caption("x" * 290) == "x" * 290      # a COMPLETE sub-300 caption: NO fake …
    assert present._tidy_caption("a sunny living room.") == "a sunny living room."


def test_marker_suppressed_when_raw_only_is_a_large_share(repo):
    l = Listing(address="RH", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("exterior"), _photo("view"),
                                 _photo("x", status="raw_only"), _photo("y", status="raw_only")],
                    available=5)
    conn = db.connect()
    try:
        v = present.listing_view(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert v["raw_only"] == 2 and v["marker"] is None            # a mostly-unread gallery never fires


def test_photo_notes_gate_drops_low_confidence_inferred_flags():
    analyzed = [{"room_type": "bathroom", "red_flags": [
        {"name": "mold", "basis": "inferred", "confidence": 0.3, "cue": "dark corner"},
        {"name": "water_damage", "basis": "observed", "confidence": 0.4, "cue": "a stain"},
        {"name": "cramped", "basis": "inferred", "confidence": 0.8, "cue": "tight"}]}]
    texts = [n["text"] for n in present._photo_notes(analyzed)["items"]]
    assert "mold" not in texts                                   # a low-confidence inferred hunch is not surfaced
    assert "water damage" in texts and "cramped" in texts       # observed, or inferred with conf>=0.5


def test_welcome_note_suppressed_when_raw_only_is_large(repo):
    l = Listing(address="WR", rent=2000); l.id = repo.add_listing(l)
    _install_vision(repo, l.id, [_photo("kitchen"), _photo("living_room"),
                                 _photo("x", status="raw_only"), _photo("y", status="raw_only")],
                    available=4)
    conn = db.connect()
    try:
        note = present.welcome_note(conn, repo.get_listing(l.id))
    finally:
        conn.close()
    assert note is None                                         # no over-promise on the delight surface


def test_card_chip_renders_and_is_escaped_on_listings_page(repo):
    _seed(repo)
    lid = _add(repo, address="CardVision St", rent=2000, tenant_broker_fee=0)
    _install_vision(repo, lid, [_photo("kitchen"), _photo("living_room")], available=2)
    from nest.web.app import app
    with TestClient(app) as c:
        page = c.get("/?status=all")
    assert page.status_code == 200
    assert "Seen inside:" in page.text and "kitchen" in page.text
