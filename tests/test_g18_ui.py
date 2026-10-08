"""G18 S7 — what Alyssa sees (§3.12, D3/D8/D14/D18).

Load-bearing (I2/I5/I7): a value read from the description carries its source on every surface
(breakdown, chips, Top Picks, Compare, the rent-stab flag) — but only while that source is
CURRENT; a text claim is never presented as verified ("confirmed for this unit", an unhedged
Compare win); the facts panel shows one honest status line, the quotes, the rejected readings
and the mined text (escaped); a correction is a hand lock every writer honours, logged, and its
Undo is a compare-and-swap. Presentation never moves a point.
"""
import json

import pytest
from starlette.testclient import TestClient

from nest import data_foundation as df, db, recommend, services
from nest.domain import nyc_rules
from nest.enrichment import evidence, note_evidence as ne
from nest.feedback import apply_feedback
from nest.models import Listing, utcnow_iso
from nest.scoring import get_engine
from nest.seed import default_preferences
from nest.web import chips, facts_view

HTML = {"accept": "text/html"}
WALKUP = "6th floor walk up. No elevator. Laundry located 1.5 blocks away."
RICH = "Rent stabilized lease. Bright and sunny. Pet friendly building. No elevator."


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3500)


def _add(repo, **kw):
    kw.setdefault("source", "streeteasy")
    kw.setdefault("rent", 2500.0)
    kw.setdefault("neighborhood", "Chelsea")
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    return l.id


def _run(fn, *a, **kw):
    conn = db.connect()
    try:
        out = fn(conn, *a, **kw)
        conn.commit()
        return out
    finally:
        conn.close()


def _listing(repo, notes, **kw):
    """A stored listing whose description has been read (rules, $0) and scored."""
    lid = _add(repo, notes=notes, **kw)
    _run(df.apply_listing_evidence, lid)
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    return lid


def _attrs(lid):
    conn = db.connect()
    try:
        return json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
    finally:
        conn.close()


def _set_attrs(lid, attrs):
    conn = db.connect()
    try:
        conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
        conn.commit()
    finally:
        conn.close()


def _set_llm(lid, **state):
    a = _attrs(lid)
    a["note_evidence"]["llm"] = {"text_hash": a["note_evidence"]["text_hash"], **state}
    _set_attrs(lid, a)


def _client():
    from nest.web.app import app
    return TestClient(app)


def _dim(score, key):
    return next(d for d in score.breakdown if d["key"] == key)


def _decisions(lid, event):
    conn = db.connect()
    try:
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT payload FROM decision_log WHERE listing_id = ? AND event_type = ? ORDER BY id", (lid, event))]
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
#  evidence_label — current provenance only                                    #
# --------------------------------------------------------------------------- #
def test_evidence_label_names_the_source_only_while_it_is_current(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    l = repo.get_listing(lid)
    assert evidence.evidence_label(l, "walkup_or_elevator") == \
        "from the listing text: '6th floor walk up. No elevator.'"
    assert evidence.evidence_label(l, "rent") is None                     # a page field: no label
    l.walkup_or_elevator = "elevator"                                      # someone changed it since
    assert evidence.evidence_label(l, "walkup_or_elevator") is None        # never cite a stale quote (I2)


def test_labels_for_a_rule_dedupes_a_quote_inside_another(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    assert evidence.labels_for(repo.get_listing(lid), ("walkup_or_elevator", "floor")) == \
        "from the listing text: '6th floor walk up. No elevator.'"


def test_trim_quote_cuts_around_the_cue_with_ellipses():
    q = ("A lovely sunny apartment with lots of closets, a renovated kitchen, hardwood floors, high "
         "ceilings, and the laundry is located 1.5 blocks away from the front door of the building.")
    a = q.index("laundry")
    out = evidence.trim_quote(q, (100, 100 + len(q)), (100 + a, 100 + a + len("laundry is located 1.5 blocks away")))
    assert out.startswith("…") and "laundry is located 1.5 blocks away" in out and len(out) <= 92
    assert evidence.trim_quote("No pets.") == "No pets."


# --------------------------------------------------------------------------- #
#  Breakdown: category + condition modes, deal-breakers — points never move    #
# --------------------------------------------------------------------------- #
def test_breakdown_carries_the_quote_in_both_modes_and_on_the_dealbreaker(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    s = repo.latest_score(lid)
    assert "from the listing text: 'Laundry located 1.5 blocks away.'" in _dim(s, "laundry")["detail"]
    assert "walkup_or_elevator=walkup, from the listing text" in _dim(s, "elevator")["detail"]
    hw = _dim(s, "high_walkup")
    assert hw["state"] == "triggered" and s.blocked
    assert hw["detail"].startswith("Triggered: ") and \
        hw["detail"].endswith("— from the listing text: '6th floor walk up. No elevator.'")


def test_estimates_keep_their_wording_and_only_estimates_get_the_approx_sign(repo):
    _seed(repo)
    lid = _add(repo, notes="")
    l = repo.get_listing(lid)
    l.attributes = {"subway_walk_min": 4, "derived": {"subway_walk_min": {
        "from": "mta_stations", "value": 4, "estimate": True, "label": "est. from map distance · 23 St"}}}
    repo.update_listing(l)
    s = services.score_and_store(repo, repo.get_listing(lid), log=False)
    assert "subway_walk_min≈4, est. from map distance · 23 St" in _dim(s, "near_subway")["detail"]
    l = repo.get_listing(lid)
    l.attributes["derived"]["subway_walk_min"] = {"from": "transit_proximity", "value": 4, "estimate": True}
    repo.update_listing(l)
    s = services.score_and_store(repo, repo.get_listing(lid), log=False)
    assert "subway_walk_min≈4, est. from station distance)" in _dim(s, "near_subway")["detail"]   # unchanged
    l = repo.get_listing(lid)
    l.attributes["derived"]["subway_walk_min"] = {"from": "listing_text", "value": 4, "quote": "4 minutes to the L"}
    repo.update_listing(l)
    s = services.score_and_store(repo, repo.get_listing(lid), log=False)
    assert "subway_walk_min=4, listing says 4 min" in _dim(s, "near_subway")["detail"]          # '=' not '≈'


def test_evidence_never_moves_a_point(repo):
    _seed(repo)
    lid = _listing(repo, RICH + " " + WALKUP)
    l = repo.get_listing(lid)
    prefs = repo.list_preferences(active_only=True)
    eng = get_engine("weighted_rule_v0")
    with_ev = eng.score(l, prefs, repo.get_settings())
    bare = repo.get_listing(lid)
    bare.attributes = {k: v for k, v in bare.attributes.items() if k not in ("derived", "note_evidence")}
    without = eng.score(bare, prefs, repo.get_settings())
    assert with_ev.total == without.total and with_ev.blocked == without.blocked
    assert [d.earned for d in with_ev.breakdown] == [d.earned for d in without.breakdown]
    assert any("listing" in d.detail for d in with_ev.breakdown)          # ...while the wording did change


def test_a_disputed_value_says_so_on_its_breakdown_line(repo):
    _seed(repo)
    lid = _add(repo, notes="Laundry located 1.5 blocks away.", laundry="in_building")
    l = repo.get_listing(lid)
    l.attributes = {"derived": {"laundry": {"from": "amenities", "evidence": "laundry", "value": "in_building"}}}
    repo.update_listing(l)
    _run(df.apply_note_evidence, lid)
    s = services.score_and_store(repo, repo.get_listing(lid), log=False)
    d = _dim(s, "laundry")["detail"]
    assert "disputed: the listing text says no laundry in the building; we kept in building (from the amenity list)" in d
    assert _dim(s, "laundry")["earned"] == 2.0                             # the kept value still scores


# --------------------------------------------------------------------------- #
#  Chips                                                                       #
# --------------------------------------------------------------------------- #
def test_chips_quote_the_description_and_name_the_source(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    cs = chips.chip_states(repo.get_listing(lid))
    assert cs["elevator"]["state"] == "no" and cs["elevator"]["quote"] == "No elevator."
    assert cs["elevator"]["source"] == "from the listing text"
    assert cs["pet"]["state"] == "yes" and cs["pet"]["source"] == "inferred from 'pet friendly'"
    assert cs["pet"]["evidence"] == "Pet friendly building."
    rs = cs["rent_stab"]
    assert rs["state"] == "yes" and rs["label"] == "Rent-stabilized (listing says)"
    assert rs["source"] == ne.LABEL_RENT_STAB and rs["evidence"] != "confirmed for this unit"


def test_rent_stab_from_text_outside_nyc_names_the_local_office(repo):
    _seed(repo)
    lid = _listing(repo, "Rent stabilized lease.", neighborhood="Jersey City")
    rs = chips.chip_states(repo.get_listing(lid))["rent_stab"]
    assert rs["source"] == nyc_rules.LABEL_RENT_STAB_OUTSIDE_NYC


def test_pet_chip_reads_cat_friendly_first_and_falls_back_only_when_unknown():
    g8 = {"llm_features": {"pet_friendly": {"value": 0.9, "confidence": 0.9, "source_quote": "pets ok"}}}
    assert chips.chip_states(Listing(attributes={**g8, "cat_friendly": False}))["pet"]["state"] == "no"
    assert chips.chip_states(Listing(attributes={**g8, "cat_friendly": True}))["pet"]["label"] == "Cats OK"
    assert chips.chip_states(Listing(attributes=dict(g8)))["pet"]["label"] == "Pets OK"   # fallback (G15)
    assert chips.chip_states(Listing(attributes={"cat_friendly": ""}))["pet"]["state"] == "unknown"


def test_a_disputed_chip_shows_both_sides_and_is_never_a_plain_yes(repo):
    _seed(repo)
    lid = _add(repo, notes="Laundry located 1.5 blocks away.", laundry="in_building")
    l = repo.get_listing(lid)
    l.attributes = {"derived": {"laundry": {"from": "amenities", "evidence": "laundry", "value": "in_building"}}}
    repo.update_listing(l)
    _run(df.apply_note_evidence, lid)
    c = chips.chip_states(repo.get_listing(lid))["laundry"]
    assert c["state"] == "disputed" and "disputed" in c["label"]
    assert "the listing text says no laundry in the building" in c["source"] and "we kept in building" in c["source"]


def test_a_hand_set_value_reads_set_by_hand(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    _run(df.correct_fact, lid, "walkup_or_elevator", "confirm")
    c = chips.chip_states(repo.get_listing(lid))["elevator"]
    assert c["source"] == "set by hand"
    day = utcnow_iso()[:10]
    assert evidence.evidence_label(repo.get_listing(lid), "walkup_or_elevator") == f"set by hand on {day}"


# --------------------------------------------------------------------------- #
#  NYC rent-stab flag, Top Picks, Compare                                      #
# --------------------------------------------------------------------------- #
def test_rent_stab_info_flag_says_listing_says_for_a_text_value(repo):
    _seed(repo)
    lid = _listing(repo, "Rent stabilized lease.")
    f = next(f for f in repo.latest_score(lid).flags if f["code"] == "rent_stabilized")
    assert "(listing says)" in f["message"] and f["verify_hint"] == ne.LABEL_RENT_STAB
    other = _add(repo, notes="", is_rent_stabilized=True)
    f2 = next(f for f in services.score_and_store(repo, repo.get_listing(other), log=False).flags
              if f["code"] == "rent_stabilized")
    assert "listing says" not in f2["message"]


def test_top_picks_reasons_carry_their_source_and_count_the_description(repo):
    _seed(repo)
    lid = _listing(repo, "Rent stabilized lease. Bright and sunny. No broker fee.", rent=2400.0)
    data = recommend.top_picks(repo)
    p = next(p for p in data["picks"] if p["listing"].id == lid)
    assert p["from_text"] == 3
    assert "(3 from the listing's description)" in (p["caveat"] or "")
    assert any("(listing says" in r for r in p["why_reasons"]), p["why_reasons"]
    fields = {pr.key: evidence.pref_fields(pr) for pr in repo.list_preferences()}
    s = repo.latest_score(lid)
    stab = next(d for d in s.breakdown if d["key"] == "rent_stabilized")
    one = type(s)(**{**s.__dict__, "breakdown": [stab]})
    assert recommend._why_reasons(repo.get_listing(lid), one, [], fields) == ["Rent-stabilized (listing says)"]
    light = next(d for d in s.breakdown if d["key"] == "natural_light")
    one = type(s)(**{**s.__dict__, "breakdown": [light]})
    assert recommend._why_reasons(repo.get_listing(lid), one, [], fields) == \
        ["Good natural light (listing says 'bright')"]


def test_a_pick_whose_confidence_rests_on_an_inferred_fact_says_so(repo):
    _seed(repo)
    # five known factors: budget, no fee, laundry, light, cats — cats only inferred ("pet friendly")
    lid = _listing(repo, "No broker fee. In-unit washer and dryer. Bright. Pet friendly building.", rent=2400.0)
    s = repo.latest_score(lid)
    assert s.metrics["confidence"] == "confident" and s.metrics["known_dims"] == 5
    p = next(p for p in recommend.top_picks(repo)["picks"] if p["listing"].id == lid)
    assert p["inferred_note"] == "confidence includes an inferred fact: cats, from 'pet friendly'"
    with _client() as c:
        assert "confidence includes an inferred fact: cats, from &#39;pet friendly&#39;" in \
            c.get("/top-picks", headers=HTML).text


def test_compare_cells_name_their_source_and_a_text_only_win_is_hedged(repo):
    _seed(repo)
    a = _listing(repo, "Rent stabilized lease. No broker fee. Laundry room in the building.")
    b = _add(repo, notes="", is_rent_stabilized=False, tenant_broker_fee=1000.0)
    services.score_and_store(repo, repo.get_listing(b), log=False)
    from nest.web.app import _compare_view
    rows = [{"listing": repo.get_listing(i), "score": repo.latest_score(i)} for i in (a, b)]
    view = _compare_view(rows)
    dims = {d["label"]: d["cells"] for d in view["dims"]}
    rs, fee = dims["Rent-stabilized"][0], dims["Broker fee"][0]
    assert rs["win"] and rs["hedge"] == ne.LABEL_RENT_STAB and rs["source"] == "listing says"
    assert fee["win"] and fee["hedge"] == "listing says — verify"
    assert dims["Laundry"][0]["source"] == "listing says"
    assert dims["Rent-stabilized"][1]["source"] is None and not dims["Rent-stabilized"][1]["hedge"]
    # a win that rests on the page itself is not hedged
    c = _add(repo, notes="", is_rent_stabilized=True)
    rows = [{"listing": repo.get_listing(i), "score": services.score_and_store(repo, repo.get_listing(i), log=False)}
            for i in (c, b)]
    cell = {d["label"]: d["cells"] for d in _compare_view(rows)["dims"]}["Rent-stabilized"][0]
    assert cell["win"] and cell["hedge"] is None
    with _client() as cl:
        page = cl.get(f"/compare?ids={a},{b}", headers=HTML).text
    assert "cmpsrc" in page and "wintag hedged" in page


# --------------------------------------------------------------------------- #
#  The facts panel: one template test per status state                         #
# --------------------------------------------------------------------------- #
def _panel_page(lid):
    with _client() as c:
        r = c.get(f"/listings/{lid}", headers=HTML)
    assert r.status_code == 200
    return r.text


def _status_line(page):
    import re
    m = re.search(r'<p class="facts-status st-([a-z_]+)">(.*?)</p>', page, re.S)
    assert m, "no facts status line"
    import html as _h
    return m.group(1), _h.unescape(m.group(2))


def test_status_no_description(repo):
    _seed(repo)
    lid = _add(repo, notes="[from search] 2 bd in Chelsea")
    assert _status_line(_panel_page(lid)) == (
        "no_description", "No description captured yet. Capture the listing's detail page and we will read it.")


def test_status_non_residential(repo):
    _seed(repo)
    lid = _listing(repo, "Retail space for lease on a busy corner, perfect for your business.")
    assert _status_line(_panel_page(lid)) == (
        "non_residential", 'This reads as a commercial listing ("Retail space for lease on a busy corner, '
                           'perfect for your business."); we did not score its description.')


def test_status_llm_owed(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    _set_llm(lid, status="owed")
    assert _status_line(_panel_page(lid)) == ("owed", "Read by rules. AI reading queued.")


def test_status_llm_unavailable_and_switched_off(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    _set_llm(lid, status="unavailable")
    assert _status_line(_panel_page(lid)) == ("unavailable", "Read by rules only. AI reading not available here.")
    _set_llm(lid, status="owed")
    repo.set_setting(df.NOTE_LLM_SETTING, False)
    assert _status_line(_panel_page(lid))[0] == "unavailable"


def test_status_llm_failed(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    _set_llm(lid, status="failed", error="timeout after 60 s", attempts=3)
    assert _status_line(_panel_page(lid)) == ("failed", "AI reading failed (timeout after 60 s). Rules results shown.")


def test_status_read_and_nothing_found(repo):
    _seed(repo)
    lid = _listing(repo, "Lovely home near the park with a great view.")
    _set_llm(lid, status="read", raw={"facts": []}, model="gpt-5-mini", prompt_version=ne.PROMPT_VERSION)
    assert _status_line(_panel_page(lid)) == (
        "nothing", "We read the description and found none of the facts we score.")


def test_status_not_read_depends_on_the_key_here(repo):
    """INTEGRATE smoke: a description the AI never read (one-time pass, hub pull) on a Nest with
    NO key said "Not read by the AI yet" + "LLM pending" on every row — a promise this Nest cannot
    keep. Without a key it is "not available here"; with one it is "not read yet"."""
    _seed(repo)
    lid = _listing(repo, WALKUP)
    _set_llm(lid, status="not_read")
    page = _panel_page(lid)
    assert _status_line(page) == ("unavailable", "Read by rules only. AI reading not available here.")
    assert "LLM unavailable" in page and "LLM pending" not in page
    assert _attrs(lid)["note_evidence"]["facts"]["floor"]["badge"] == "LLM pending"   # stored badge untouched
    repo.set_setting("secret_openai_api_key", "sk-test-not-used")    # GET never calls the model
    page = _panel_page(lid)
    assert _status_line(page) == ("not_read", "Read by rules. Not read by the AI yet.")
    assert "LLM pending" in page


def test_status_read_with_facts_names_the_prompt(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    _set_llm(lid, status="read", raw={"facts": []}, model="gpt-5-mini", prompt_version=ne.PROMPT_VERSION)
    key, line = _status_line(_panel_page(lid))
    assert key == "read" and f"read with prompt v{ne.PROMPT_VERSION}, gpt-5-mini" in line


def test_panel_rows_quotes_rejections_and_the_escaped_mined_text(repo):
    _seed(repo)
    text = ('Cats allowed. Call <i>now</i> today. <script>alert("x")</script> & No elevator. '
            'Pet Deposit (where applicable).')
    lid = _listing(repo, text)
    with _client() as c:                    # (start-up passes first: they rewrite note_evidence)
        a = _attrs(lid)
        a["note_evidence"]["rejected"].append({"target": "laundry", "by": "llm", "reason": "quote not in the text",
                                               "quote": "<b>W/D</b>", "value": "in_unit", "status": "rejected"})
        _set_attrs(lid, a)
        page = c.get(f"/listings/{lid}", headers=HTML).text
    assert '<script>alert("x")</script>' not in page and "&lt;script&gt;alert(" in page
    assert "<i>now</i>" not in page and "Call &lt;i&gt;now&lt;/i&gt; today." in page   # text between marks
    assert "<mark>Cats allowed.</mark>" in page                           # the quoted span is highlighted
    assert "<b>W/D</b>" not in page and "&lt;b&gt;W/D&lt;/b&gt;" in page  # a rejected quote is escaped too
    assert "readings not used" in page or "reading not used" in page      # collapsed below
    assert 'id="fact-cat_friendly"' in page and "Is &ldquo;yes&rdquo; right?" in page


def test_highlight_merges_overlaps_and_ignores_bad_spans():
    out = facts_view.highlight("a <b> c", [(2, 5), (3, 4), (99, 120), ("x", 1)])
    assert str(out) == "a <mark>&lt;b&gt;</mark> c"


def test_unknown_breakdown_rows_get_a_hint(repo):
    _seed(repo)
    stub = _add(repo, notes="[from search] studio")
    services.score_and_store(repo, repo.get_listing(stub), log=False)
    read = _listing(repo, WALKUP)
    page = _panel_page(stub)
    assert "&middot; no description captured" in page
    page = _panel_page(read)
    assert "&middot; not stated in the description" in page             # e.g. dishwasher, never stated


# --------------------------------------------------------------------------- #
#  The correction route and its Undo                                           #
# --------------------------------------------------------------------------- #
def test_confirm_locks_the_reading_logs_it_and_rescores_only_that_listing(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    other = _listing(repo, WALKUP)
    before_other = repo.latest_score(other).id
    with _client() as c:
        r = c.post(f"/listings/{lid}/facts", data={"target": "cat_friendly", "verdict": "confirm"}, headers=HTML)
    assert r.status_code == 200 and "Saved — set by hand." in r.text
    entry = _attrs(lid)["derived"]["cat_friendly"]
    assert entry["from"] == "human" and entry["value"] is True and entry["verdict"] == "confirm"
    assert entry["prior"]["value"] is True and entry["prior"]["entry"]["from"] == "listing_text"
    assert _decisions(lid, "correction")[-1]["target"] == "cat_friendly"
    assert repo.latest_score(other).id == before_other                    # only this listing was rescored
    assert "Set by hand on" in r.text and "/facts/undo" in r.text


def test_wrong_boolean_takes_the_opposite_and_rescores(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    assert _dim(repo.latest_score(lid), "cat_friendly")["state"] == "good"
    with _client() as c:
        c.post(f"/listings/{lid}/facts", data={"target": "cat_friendly", "verdict": "wrong"}, headers=HTML)
    l = repo.get_listing(lid)
    assert l.attributes["cat_friendly"] is False and l.attributes["derived"]["cat_friendly"]["verdict"] == "wrong"
    assert _dim(repo.latest_score(lid), "cat_friendly")["state"] == "bad"


def test_wrong_category_uses_the_picker_else_becomes_unknown_never_a_complement(repo):
    _seed(repo)
    lid = _listing(repo, "In-unit washer and dryer. No elevator.")
    with _client() as c:
        c.post(f"/listings/{lid}/facts", data={"target": "laundry", "verdict": "wrong", "value": ""}, headers=HTML)
        l = repo.get_listing(lid)
        assert l.laundry == "unknown"                                      # never 'none' (no invented complement)
        e = l.attributes["derived"]["laundry"]
        assert e["from"] == "human" and e["value"] is None and e["verdict"] == "wrong"
        c.post(f"/listings/{lid}/facts", data={"target": "walkup_or_elevator", "verdict": "wrong",
                                               "value": "elevator"}, headers=HTML)
    assert repo.get_listing(lid).walkup_or_elevator == "elevator"


def test_wrong_number_and_unknown(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    with _client() as c:
        c.post(f"/listings/{lid}/facts", data={"target": "floor", "verdict": "wrong", "value": "4"}, headers=HTML)
        assert repo.get_listing(lid).floor == 4
        r = c.post(f"/listings/{lid}/facts", data={"target": "floor", "verdict": "wrong", "value": "999"},
                   headers=HTML)
        assert "Nothing was saved" in r.text and repo.get_listing(lid).floor == 4   # out of range: refused
        c.post(f"/listings/{lid}/facts", data={"target": "walkup_or_elevator", "verdict": "unknown"}, headers=HTML)
    l = repo.get_listing(lid)
    assert l.walkup_or_elevator == "unknown" and l.attributes["derived"]["walkup_or_elevator"]["value"] is None
    # a hand-set unknown is honoured by the next description pass (I7)
    _run(df.apply_note_evidence, lid)
    assert repo.get_listing(lid).walkup_or_elevator == "unknown"


def test_a_stale_page_is_refused(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    with _client() as c:
        r = c.post(f"/listings/{lid}/facts", data={"target": "floor", "verdict": "confirm",
                                                   "seen": df.reading_token(5)}, headers=HTML)
    assert "The reading changed since this page was loaded" in r.text
    assert _attrs(lid)["derived"]["floor"]["from"] == "listing_text"


def test_correction_closes_the_conflict_and_undo_reopens_it(repo):
    _seed(repo)
    lid = _add(repo, notes="Laundry located 1.5 blocks away.", laundry="in_building")
    l = repo.get_listing(lid)
    l.attributes = {"derived": {"laundry": {"from": "amenities", "evidence": "laundry", "value": "in_building"}}}
    repo.update_listing(l)
    _run(df.apply_note_evidence, lid)
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    assert any(f["code"] == "text_conflict_laundry" for f in repo.latest_score(lid).flags)
    with _client() as c:
        c.post(f"/listings/{lid}/facts", data={"target": "laundry", "verdict": "confirm"}, headers=HTML)
        l = repo.get_listing(lid)
        assert l.laundry == "none" and not ne.open_conflicts(l.attributes)
        assert not any(f["code"] == "text_conflict_laundry" for f in repo.latest_score(lid).flags)
        assert _decisions(lid, "correction")[-1]["closed_conflicts"][0]["target"] == "laundry"
        at = l.attributes["derived"]["laundry"]["at"]
        r = c.post(f"/listings/{lid}/facts/undo", data={"target": "laundry", "at": at}, headers=HTML)
    assert "Undone — the earlier value and its source are back." in r.text
    l = repo.get_listing(lid)
    assert l.laundry == "in_building" and l.attributes["derived"]["laundry"]["from"] == "amenities"
    assert [c["target"] for c in ne.open_conflicts(l.attributes)] == ["laundry"]


def test_undo_is_a_compare_and_swap(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    with _client() as c:
        c.post(f"/listings/{lid}/facts", data={"target": "is_rent_stabilized", "verdict": "wrong"}, headers=HTML)
        at = _attrs(lid)["derived"]["is_rent_stabilized"]["at"]
        r = c.post(f"/listings/{lid}/facts/undo", data={"target": "is_rent_stabilized", "at": "2001-01-01"},
                   headers=HTML)
        assert "this value changed since; nothing was undone" in r.text   # the provenance moved
        conn = db.connect()
        conn.execute("UPDATE listings SET is_rent_stabilized = NULL WHERE id = ?", (lid,))   # the value moved
        conn.commit()
        conn.close()
        r = c.post(f"/listings/{lid}/facts/undo", data={"target": "is_rent_stabilized", "at": at}, headers=HTML)
    assert "this value changed since; nothing was undone" in r.text
    l = repo.get_listing(lid)
    assert l.is_rent_stabilized is None and l.attributes["derived"]["is_rent_stabilized"]["from"] == "human"
    assert all("undo_of" not in p for p in _decisions(lid, "correction"))


def test_undo_restores_the_value_and_its_text_provenance(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    before = _attrs(lid)["derived"]["good_light"]
    with _client() as c:
        c.post(f"/listings/{lid}/facts", data={"target": "good_light", "verdict": "wrong"}, headers=HTML)
        assert repo.get_listing(lid).attributes["good_light"] is False
        at = _attrs(lid)["derived"]["good_light"]["at"]
        c.post(f"/listings/{lid}/facts/undo", data={"target": "good_light", "at": at}, headers=HTML)
    a = _attrs(lid)
    assert a["good_light"] is True and a["derived"]["good_light"] == before
    assert _decisions(lid, "correction")[-1]["undo_of"] == at


def test_cross_site_correction_and_undo_are_refused(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    with _client() as c:
        r = c.post(f"/listings/{lid}/facts", data={"target": "cat_friendly", "verdict": "wrong"},
                   headers={"sec-fetch-site": "cross-site"})
        assert r.status_code == 403
        r = c.post(f"/listings/{lid}/facts", data={"target": "cat_friendly", "verdict": "wrong"},
                   headers={"origin": "https://evil.example"})
        assert r.status_code == 403
        r = c.post(f"/listings/{lid}/facts/undo", data={"target": "cat_friendly", "at": "x"},
                   headers={"sec-fetch-site": "cross-site"})
        assert r.status_code == 403
    assert _attrs(lid)["derived"]["cat_friendly"]["from"] == "listing_text" and not _decisions(lid, "correction")


def test_a_page_from_another_dataset_is_refused(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    with _client() as c:
        r = c.post(f"/listings/{lid}/facts?_ds=some-other-dataset",
                   data={"target": "cat_friendly", "verdict": "wrong"}, headers={"accept": "application/json"})
    assert r.status_code == 409 and _attrs(lid)["derived"]["cat_friendly"]["from"] == "listing_text"


def test_the_routes_are_public_in_the_policy_table():
    from nest.web import auth
    assert auth.ROUTE_POLICY[("POST", "/listings/{listing_id}/facts")] == auth.PUBLIC
    assert auth.ROUTE_POLICY[("POST", "/listings/{listing_id}/facts/undo")] == auth.PUBLIC
    assert auth.classify("POST", "/listings/7/facts") == auth.PUBLIC


# --------------------------------------------------------------------------- #
#  VERIFY V4-3: the paired fee fields follow each other on a correction         #
# --------------------------------------------------------------------------- #
NO_FEE = "NO BROKER FEE!! Sunny studio near the park."


def _fee_listing(repo):
    lid = _listing(repo, NO_FEE, address="417 Paired St")
    a = _attrs(lid)
    assert a["derived"]["tenant_broker_fee"]["from"] == a["derived"]["is_no_fee"]["from"] == "listing_text"
    return lid


def _no_fee_list(c):
    return c.get("/?status=all&no_fee=true&q=417+Paired", headers=HTML).text


def test_correcting_the_broker_fee_moves_the_no_fee_status_and_undo_restores_both(repo):
    _seed(repo)
    lid = _fee_listing(repo)
    before = _attrs(lid)["derived"]
    with _client() as c:
        assert "417 Paired St" in _no_fee_list(c)
        c.post(f"/listings/{lid}/facts", data={"target": "tenant_broker_fee", "verdict": "wrong",
                                               "value": "3000"}, headers=HTML)
        l = repo.get_listing(lid)
        fee, nofee = l.attributes["derived"]["tenant_broker_fee"], l.attributes["derived"]["is_no_fee"]
        assert l.tenant_broker_fee == 3000.0 and l.is_no_fee is False          # the pair agrees again
        assert fee["from"] == nofee["from"] == "human" and fee["paired"] == "is_no_fee"
        assert nofee["verdict"] == df.PAIRED_VERDICT and nofee["paired_with"] == "tenant_broker_fee"
        assert nofee["at"] == fee["at"] and nofee["prior"]["value"] is True
        assert _decisions(lid, "correction")[-1]["paired"]["target"] == "is_no_fee"
        assert "417 Paired St" not in _no_fee_list(c)                         # no "No fee" listing any more
        page = c.get(f"/listings/{lid}", headers=HTML).text
        assert "to match the broker fee set by hand; Undo restores both" in page
        # a later description pass honours both hand values (I7)
        _run(df.apply_note_evidence, lid)
        assert repo.get_listing(lid).is_no_fee is False
        # Undo from the partner's row undoes the correction it followed: both come back
        r = c.post(f"/listings/{lid}/facts/undo", data={"target": "is_no_fee", "at": nofee["at"]}, headers=HTML)
        assert "Undone" in r.text
        l = repo.get_listing(lid)
        assert l.tenant_broker_fee == 0.0 and l.is_no_fee is True
        assert l.attributes["derived"]["tenant_broker_fee"] == before["tenant_broker_fee"]
        assert l.attributes["derived"]["is_no_fee"] == before["is_no_fee"]
        assert _decisions(lid, "correction")[-1]["restored_pair"] == {"target": "is_no_fee", "restored": True}
        assert "417 Paired St" in _no_fee_list(c)


def test_no_fee_status_marked_wrong_makes_the_text_fee_unknown(repo):
    _seed(repo)
    lid = _fee_listing(repo)
    conn = db.connect()
    try:
        out = df.correct_fact(conn, lid, "is_no_fee", "wrong")
        conn.commit()
    finally:
        conn.close()
    l = repo.get_listing(lid)
    assert out["paired"] == "tenant_broker_fee" and l.is_no_fee is False and l.tenant_broker_fee is None
    e = l.attributes["derived"]["tenant_broker_fee"]
    assert e["from"] == "human" and e["value"] is None and e["verdict"] == df.PAIRED_VERDICT
    conn = db.connect()
    try:
        assert df.undo_fact_correction(conn, lid, "is_no_fee", out["at"])["ok"]
        conn.commit()
    finally:
        conn.close()
    l = repo.get_listing(lid)
    assert l.is_no_fee is True and l.tenant_broker_fee == 0.0
    assert l.attributes["derived"]["tenant_broker_fee"]["from"] == "listing_text"


def test_a_fee_partner_the_text_does_not_hold_is_left_alone(repo):
    """Only a partner the description still holds follows; a page / structured value is never
    touched by a correction of the other field, and confirming a consistent pair moves nothing."""
    _seed(repo)
    lid = _fee_listing(repo)
    a = _attrs(lid)
    a["derived"]["is_no_fee"] = {"from": "structured", "value": True}
    _set_attrs(lid, a)
    conn = db.connect()
    try:
        out = df.correct_fact(conn, lid, "tenant_broker_fee", "wrong", "2500")
        conn.commit()
    finally:
        conn.close()
    l = repo.get_listing(lid)
    assert out["paired"] is None and l.is_no_fee is True
    assert l.attributes["derived"]["is_no_fee"] == {"from": "structured", "value": True}
    other = _fee_listing(repo)
    conn = db.connect()
    try:
        assert df.correct_fact(conn, other, "tenant_broker_fee", "confirm")["paired"] is None
        conn.commit()
    finally:
        conn.close()
    assert _attrs(other)["derived"]["is_no_fee"]["from"] == "listing_text"


def test_undo_leaves_a_partner_that_moved_since(repo):
    """The partner is restored only while it still holds the value it was set to (the CAS)."""
    _seed(repo)
    lid = _fee_listing(repo)
    conn = db.connect()
    try:
        out = df.correct_fact(conn, lid, "tenant_broker_fee", "wrong", "3000")
        conn.execute("UPDATE listings SET is_no_fee = NULL WHERE id = ?", (lid,))
        res = df.undo_fact_correction(conn, lid, "tenant_broker_fee", out["at"])
        conn.commit()
    finally:
        conn.close()
    l = repo.get_listing(lid)
    assert res["ok"] and l.tenant_broker_fee == 0.0 and l.is_no_fee is None
    assert _decisions(lid, "correction")[-1]["restored_pair"] is None


# --------------------------------------------------------------------------- #
#  VERIFY V4-4 / V4-5: plain words; "Complete this listing" after a reading     #
# --------------------------------------------------------------------------- #
def test_facts_panel_names_category_values_in_plain_words(repo):
    _seed(repo)
    lid = _listing(repo, WALKUP)
    page = _panel_page(lid)
    facts = page[page.index('id="facts"'):page.index("</section>", page.index('id="facts"'))]
    assert '<span class="fact-val">walk-up</span>' in facts
    assert "Is &ldquo;walk-up&rdquo; right?" in facts
    assert '<span class="fact-val">no laundry in the building</span>' in facts
    assert "Is &ldquo;no laundry in the building&rdquo; right?" in facts
    assert '<option value="in_unit">in unit</option>' in facts and '<option value="elevator">elevator</option>' in facts
    import re
    shown = re.sub(r'(?:value|id|name)="[^"]*"', "", facts)               # what a person reads
    assert "walkup" not in shown and ">none<" not in shown and "&ldquo;none&rdquo;" not in shown


def test_complete_this_listing_says_not_stated_once_the_description_was_read(repo):
    _seed(repo)
    url = "https://streeteasy.com/building/1-test-street-new_york/2b"
    read = _listing(repo, WALKUP, url=url)
    page = _panel_page(read)
    box = page[page.index('id="complete"'):page.index("</section>", page.index('id="complete"'))]
    assert "<b>Pet</b> — not stated in the description." in box
    assert "<b>Rent-stab</b> — not stated in the description." in box
    assert "not captured yet" not in box and "needs a read of the listing text" not in box
    assert "confirmed" not in box and "its description was read" in box
    stub = _add(repo, notes="", url=url + "x")                              # nothing read yet: the G15 copy
    page = _panel_page(stub)
    box = page[page.index('id="complete"'):page.index("</section>", page.index('id="complete"'))]
    assert "<b>Pet</b> — needs a read of the listing text." in box and "not captured yet" in box
    assert "to capture its detail page" in box and "confirmed" not in box


# --------------------------------------------------------------------------- #
#  Feedback trace (logging only)                                               #
# --------------------------------------------------------------------------- #
def test_weight_changes_record_the_reading_and_the_panel_counts_them(repo):
    _seed(repo)
    lid = _listing(repo, RICH, rent=2400.0)
    apply_feedback(repo, lid, "like", "")
    notes = {p["pref"]: p for p in _decisions(lid, "weight_change")}
    cat = notes["cat_friendly"]
    assert cat["field"] == "cat_friendly" and cat["value"] is True
    assert cat["provenance"]["from"] == "listing_text" and cat["provenance"]["inferred"] is True
    assert notes["within_budget"]["provenance"] is None                    # a page field: no reading
    page = _panel_page(lid)
    assert "This reading was used in 1 weight change (see" in page
