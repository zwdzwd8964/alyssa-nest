"""G19 S1 — the listing page's Simple | Full views (§3.1, Q9–Q13).

Load-bearing: every section is still rendered server-side (the older detail-page tests keep their
text); a Full-only block carries ``data-full``, a Simple-only one ``data-simple``, and the CSS hides
whole blocks by the article's ``data-view``. Simple is the default; ``?view=`` picks a view (and the
page remembers it); a link to a Full-only anchor switches to Full first. In Simple a value read
from the description carries a quiet "from the description" tag (its quote on hover), "confirmed"
once set by hand — presentation only, no value changes (I2).
"""
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from starlette.testclient import TestClient

from nest import data_foundation as df, db, services
from nest.enrichment import note_evidence as ne
from nest.feedback import apply_feedback
from nest.models import Listing, utcnow_iso
from nest.seed import default_preferences
from nest.vision import engines as vengines, store as vstore
from nest.vision.present import ENGINE
from nest.web import chips

ROOT = Path(__file__).resolve().parent.parent
HTML = {"accept": "text/html"}
RICH = ("6th floor walk up. No elevator. Rent stabilized lease. Pet friendly building. "
        "Security deposit $2,000. Application fee $20. Call <b>now</b> & ask.")

# §3.1: every section of the page and the view(s) it shows in.
BOTH, FULL, SIMPLE = "both", "full", "simple"
SECTIONS = {
    "Where it is": BOTH,                  # the map (S2): both views
    "What we know about this unit": BOTH,
    "What the photos actually show": FULL,
    "What each photo shows": FULL,
    "What the photos answer": FULL,       # G20 (§3.7): the photos' answers and their review
    "The real numbers": BOTH,
    "How this listing changed": FULL,
    "What to know — the good and the bad": BOTH,
    "Rent-stabilization signal": FULL,
    "Why this score": FULL,
    "What we read in the description": FULL,
    "Complete this listing": FULL,
    "How do you feel about it?": BOTH,
    "Your history with this place": FULL,
    "Notes": SIMPLE,                      # the description text (it was captured): Simple only
}


# --------------------------------------------------------------------------- #
#  Helpers                                                                     #
# --------------------------------------------------------------------------- #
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


def _install_vision(listing_id, rooms):
    """Gallery photos + one ledger-engine reading each (the real store path, as test_g14 does)."""
    conn = db.connect()
    per = []
    try:
        for i, room in enumerate(rooms):
            cur = conn.execute(
                "INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
                "download_status, position, created_at) VALUES (?,?,?,?,?,?,?)",
                (listing_id, "http://x/%d/%d.webp" % (listing_id, i), "gallery",
                 "/local/%d/%d.webp" % (listing_id, i), "done", i, "2026-07-10T00:00:00"))
            conn.commit()
            pi = {"media_id": cur.lastrowid, "room_type": room, "caption": "a %s we read" % room,
                  "features": [], "red_flags": [], "appeal": {"score": 60, "confidence": 0.5, "cues": []},
                  "parse_status": "analyzed"}
            vstore.write_vision(conn, cur.lastrowid, listing_id, ENGINE, "gpt-5-mini", "h%d" % cur.lastrowid,
                                pi, engine_version="1")
            per.append(pi)
        vstore.write_listing_profile(conn, listing_id, ENGINE, vengines.aggregate(per))
    finally:
        conn.close()


def _rich(repo):
    """One listing that shows every section of the §3.1 table."""
    _seed(repo)
    lid = _listing(repo, RICH)          # (no unit URL: a unit '2B' would dispute the 6th floor, D25)
    a = _attrs(lid)
    a["rentstab_building_signal"] = {"note": "This building is on the DHCR list.", "units": 12,
                                     "as_of": "2023", "source": "DHCR"}
    a["conflicts"] = [{"field": "rent", "kept": 2500, "seen": 2600, "page_kind": "search",
                       "seen_at": "2026-10-01T00:00:00"}]
    _set_attrs(lid, a)
    _install_vision(lid, ["kitchen", "living_room", "bedroom"])
    apply_feedback(repo, lid, "save", "the light")
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    return lid


def _get(path):
    from nest.web.app import app
    with TestClient(app) as c:
        r = c.get(path, headers=HTML)
    assert r.status_code == 200, path
    return r.text


class _Blocks(HTMLParser):
    """Every <section> (its attributes + its first <h3>'s own text) and every element that
    carries data-full / data-simple (tag, class, attributes)."""

    def __init__(self):
        super().__init__()
        self.sections, self.marked = [], []
        self._sec = None
        self._h3 = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "data-full" in a or "data-simple" in a:
            self.marked.append((tag, a.get("class") or "", a))
        if tag == "section":
            self._sec = {"attrs": a, "h3": None}
            self.sections.append(self._sec)
        elif tag == "h3" and self._sec is not None and self._sec["h3"] is None:
            self._h3, self._sec["h3"] = True, ""
        elif tag == "small":
            self._h3 = False

    def handle_endtag(self, tag):
        if tag == "h3":
            self._h3 = False

    def handle_data(self, data):
        if self._h3:
            self._sec["h3"] += data


def _view_of(attrs):
    if "data-full" in attrs and "data-simple" in attrs:
        return "both-marked"
    return FULL if "data-full" in attrs else SIMPLE if "data-simple" in attrs else BOTH


def _sections(page):
    p = _Blocks()
    p.feed(page)
    return {(s["h3"] or "").strip(): _view_of(s["attrs"]) for s in p.sections if s["h3"] is not None}, p


def _article_open(page):
    m = re.search(r'<article class="detail" data-view="([a-z]*)">', page)
    assert m, "no detail article"
    return m


# --------------------------------------------------------------------------- #
#  The section table (§3.1)                                                    #
# --------------------------------------------------------------------------- #
def test_every_section_renders_and_is_marked_for_its_view(repo):
    lid = _rich(repo)
    page = _get(f"/listings/{lid}?fb=ok")
    found, p = _sections(page)
    assert found == SECTIONS                                   # every row of the table, nothing else
    gallery = [s for s in p.sections if (s["attrs"].get("class") or "").startswith("gallery")]
    assert len(gallery) == 1 and _view_of(gallery[0]["attrs"]) == BOTH
    # Q9: the deal-breaker banner and the feedback toast show in both views
    assert re.search(r'<div class="banner blocked">', page)
    assert re.search(r'<div class="toast">Thanks', page)
    # the feedback buttons in both; the long hint Full only
    hint = re.search(r'<p class="hint"([^>]*)>With Like or Reject', page)
    assert hint and "data-full" in hint.group(1)
    fb = page[page.index("How do you feel about it?"):page.index('<p class="hint"')]
    assert 'value="like"' in fb and "data-full" not in fb and "data-simple" not in fb
    # nothing is ever marked for both views at once
    assert all(_view_of(a) != "both-marked" for _, _, a in p.marked)


def test_full_only_text_is_still_rendered_with_no_view_param(repo):
    lid = _rich(repo)
    page = _get(f"/listings/{lid}")
    assert _article_open(page).group(1) == "simple"
    for text in ("What the photos actually show", "What we read here:", "Why this score",
                 "With Like or Reject, naming one of your preferences", 'id="facts"', 'id="complete"'):
        assert text in page                                     # hidden by CSS, never dropped


def test_thumbnail_only_note_is_full_only(repo):
    _seed(repo)
    lid = _add(repo, notes="", attributes={"image": "http://x/thumb.webp"})
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    page = _get(f"/listings/{lid}")
    m = re.search(r'<p class="gallery-note"([^>]*)>Only the search thumbnail', page)
    assert m and "data-full" in m.group(1)


def test_notes_without_a_description_show_in_both_views(repo):
    _seed(repo)
    lid = _add(repo, notes="[from search] 2 bd in Chelsea")       # not a description: not read
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    found, _ = _sections(_get(f"/listings/{lid}"))
    assert found["Notes"] == BOTH and "What we read in the description" in found


def test_simple_notes_show_the_description_text_escaped(repo):
    lid = _rich(repo)
    page = _get(f"/listings/{lid}")
    i = page.index("Notes <small>")
    sec = page[page.rindex("<section", 0, i):page.index("</section>", i)]
    assert "data-simple" in sec and 'class="notes notes-desc"' in sec
    assert "Security deposit $2,000. Application fee $20." in sec
    assert "Call &lt;b&gt;now&lt;/b&gt; &amp; ask." in sec and "<b>now</b>" not in page   # escaped (untrusted)
    assert page.count("<h3>Notes") == 1                        # the Full rule's Notes is not repeated


# --------------------------------------------------------------------------- #
#  The toggle and ?view=                                                       #
# --------------------------------------------------------------------------- #
def _toggle(page):
    head = page[page.index('<header class="detail-head">'):page.index("</header>", page.index('<header class="detail-head">'))]
    m = re.search(r'<form class="viewtoggle" method="get" action="(/listings/\d+)"[^>]*role="group"[^>]*>(.*?)</form>',
                  head, re.S)
    assert m, "no Simple | Full toggle in the header"
    buttons = re.findall(r'<button type="submit" name="view" value="(simple|full)" aria-pressed="(true|false)"[^>]*>(\w+)</button>',
                         m.group(2))
    return m.group(1), buttons


def test_the_toggle_is_a_segmented_pair_of_buttons_in_the_header(repo):
    lid = _rich(repo)
    action, buttons = _toggle(_get(f"/listings/{lid}"))
    assert action == f"/listings/{lid}"                         # without script: a plain GET ?view=
    assert buttons == [("simple", "true", "Simple"), ("full", "false", "Full")]


def test_view_param_sets_the_initial_view_and_anything_else_is_simple(repo):
    lid = _rich(repo)
    for q, want in (("?view=full", "full"), ("?view=simple", "simple"), ("?view=FULL", "simple"),
                    ("?view=evil%22%3E", "simple"), ("", "simple")):
        page = _get(f"/listings/{lid}{q}")
        assert _article_open(page).group(1) == want, q
        _, buttons = _toggle(page)
        assert dict((v, p) for v, p, _ in buttons) == {"simple": str(want == "simple").lower(),
                                                       "full": str(want == "full").lower()}


def test_the_stored_view_is_applied_before_the_page_is_parsed(repo):
    lid = _rich(repo)
    page = _get(f"/listings/{lid}")
    m = re.search(r'<article class="detail" data-view="simple">\s*<script>(.*?)</script>', page, re.S)
    assert m, "the view script must come right after the article's opening tag"
    early = m.group(1)
    assert "nest_detail_view" in early and "localStorage.setItem" in early and "localStorage.getItem" in early
    assert "get('view')" in early and early.count("try {") == 3          # every storage access guarded
    assert "setAttribute('data-view'" in early


def test_anchors_to_full_only_blocks_switch_to_full(repo):
    lid = _rich(repo)
    page = _get(f"/listings/{lid}")
    tail = page[page.index("Notes <small>"):page.index("</article>")]
    m = re.search(r"<script>(.*?)</script>", tail, re.S)
    assert m, "no toggle / anchor script"
    js = m.group(1)
    assert "closest('[data-full]')" in js and "setView('full')" in js
    assert "location.hash" in js and "'hashchange'" in js and "addEventListener('click'" in js
    assert "history.replaceState" in js and "localStorage.setItem" in js and "aria-pressed" in js
    assert "try {" in js and "catch (e)" in js
    # the anchors the page links to live inside data-full blocks (so the script finds them)
    for anchor in ('id="facts"', 'id="complete"'):                 # the section itself is data-full
        i = page.index(anchor)
        assert "data-full" in page[page.rindex("<", 0, i):page.index(">", i)], anchor
    li = page.index('id="fact-')                                      # a fact row sits in #facts
    assert 'id="facts" data-full' in page[page.rindex("<section", 0, li):li]
    assert 'href="#complete"' in page                           # the chips link there from Simple


def _late_script(page):
    tail = page[page.index("Notes <small>"):page.index("</article>")]
    m = re.search(r"<script>(.*?)</script>", tail, re.S)
    assert m, "no toggle / anchor script"
    return m.group(1)


def _js_fn(js, name):
    """The body of ``function <name>(...) { ... }`` in the page's script (brace-matched)."""
    j, depth = js.index("{", js.index("function %s(" % name)), 0
    for k in range(j, len(js)):
        depth += {"{": 1, "}": -1}.get(js[k], 0)
        if depth == 0:
            return js[j:k + 1]
    raise AssertionError("unbalanced function " + name)


def test_an_anchor_shows_full_for_this_visit_only_and_the_toggle_clears_it(repo):
    """S6 (S5-1): following a link to a Full-only block (a chip's pointer, a review redirect's
    #vr-…) showed Full AND stored it, so every later listing opened in Full, and after toggling
    back to Simple the #anchor in the URL forced Full again on a reload. Now only the reader's own
    choice (the toggle, ?view=) is remembered, and the toggle drops a stale ?view= and #anchor."""
    lid = _rich(repo)
    js = _late_script(_get(f"/listings/{lid}"))
    set_view, reveal, clean = _js_fn(js, "setView"), _js_fn(js, "reveal"), _js_fn(js, "cleanUrl")
    assert "data-view" in set_view and "localStorage" not in set_view          # showing is not choosing
    assert "setView('full')" in reveal
    assert "localStorage" not in reveal and "remember(" not in reveal         # an anchor is not a choice
    # the one storage write is remember(), and only the toggle's click calls it
    assert js.count("localStorage.setItem") == 1 and "localStorage.setItem" in _js_fn(js, "remember")
    assert js.count("remember(") == 2                                         # its definition + the toggle
    assert re.search(r"btns\[i\]\.addEventListener\('click', function \(e\) \{ e\.preventDefault\(\); "
                     r"setView\(this\.value\); remember\(this\.value\); cleanUrl\(\); \}\)", js)
    # the toggle drops both a ?view= and an #anchor, so a reload honours the choice
    assert "searchParams.delete('view')" in clean and "u.hash" in clean
    assert "history.replaceState(history.state, '', u.pathname + u.search)" in clean
    assert "u.pathname + u.search + u.hash" not in js
    # a linked item inside a closed fold (the more-notes / not-used folds) is opened, then shown
    assert "'DETAILS'" in reveal and ".open = true" in reveal


def test_the_capture_prompt_on_a_chip_is_full_only(repo):
    """S6 (S5-4): "Capture to confirm →" is the maker's task (and its jump to #complete forced Full);
    Simple keeps only a disputed chip's "See what we read →" pointer."""
    _seed(repo)
    lid = _add(repo, notes="Laundry located 1.5 blocks away.", laundry="in_building")
    l = repo.get_listing(lid)
    l.attributes = {"derived": {"laundry": {"from": "amenities", "evidence": "laundry", "value": "in_building"}}}
    repo.update_listing(l)
    _run(df.apply_note_evidence, lid)
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    page = _get(f"/listings/{lid}")
    know = page[page.index("What we know about this unit"):page.index("</section>", page.index("What we know about this unit"))]
    capture = re.findall(r'<a class="kn-capture" href="#complete"([^>]*)>Capture to confirm', know)
    assert capture and all("data-full" in a for a in capture)                # every one of them
    disputed = re.findall(r'<a class="kn-capture" href="#facts"([^>]*)>See what we read', know)
    assert len(disputed) == 1 and "data-full" not in disputed[0] and "data-simple" not in disputed[0]


def test_css_hides_whole_blocks_by_view_and_prints_without_the_toggle():
    css = (ROOT / "nest" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    block = css[css.index("G19 the listing page"):]
    assert re.search(r'\.detail\[data-view="simple"\] \[data-full\],\s*\.detail\[data-view="full"\] '
                     r'\[data-simple\] \{ display: none !important; \}', block)
    assert re.search(r"@media print \{\s*\.viewtoggle \{ display: none; \}", block)


# --------------------------------------------------------------------------- #
#  Simple's quiet source tags (Q11)                                            #
# --------------------------------------------------------------------------- #
def test_chip_tags_say_from_the_description_with_the_quote_on_hover(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    cs = chips.chip_states(repo.get_listing(lid))
    el = cs["elevator"]
    assert el["tag"] == "from the description" and el["tag_title"] == "“6th floor walk up. No elevator.”"
    assert el["source"] == "from the listing text" and el["quote"] == "6th floor walk up. No elevator."      # Full: unchanged
    assert cs["pet"]["tag"] == "from the description"
    assert cs["pet"]["tag_title"] == "“Pet friendly building.” — inferred from 'pet friendly'"
    assert cs["rent_stab"]["tag"] == "from the description" and ne.LABEL_RENT_STAB in cs["rent_stab"]["tag_title"]
    assert cs["laundry"]["tag"] is None and cs["laundry"]["state"] == "unknown"         # nothing read: no tag


def test_a_value_set_by_hand_reads_confirmed(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    _run(df.correct_fact, lid, "walkup_or_elevator", "confirm")
    el = chips.chip_states(repo.get_listing(lid))["elevator"]
    assert el["tag"] == "confirmed" and el["tag_title"] == f"set by hand on {utcnow_iso()[:10]}"
    _run(df.correct_fact, lid, "cat_friendly", "unknown")                 # hand-set unknown: no claim
    pet = chips.chip_states(repo.get_listing(lid))["pet"]
    assert pet["state"] == "unknown" and pet["tag"] is None


def test_page_fields_disputes_and_g8_readings(repo):
    _seed(repo)
    plain = chips.chip_states(Listing(walkup_or_elevator="elevator", laundry="in_unit"))
    assert plain["elevator"]["tag"] is None and plain["laundry"]["tag"] is None   # the page's own data
    g8 = {"llm_features": {"pet_friendly": {"value": 0.9, "confidence": 0.9, "source_quote": "pets ok"}}}
    pet = chips.chip_states(Listing(attributes=g8))["pet"]
    assert pet["label"] == "Pets OK" and pet["tag"] == "from the description" and pet["tag_title"] == "“pets ok”"
    lid = _add(repo, notes="Laundry located 1.5 blocks away.", laundry="in_building")
    l = repo.get_listing(lid)
    l.attributes = {"derived": {"laundry": {"from": "amenities", "evidence": "laundry", "value": "in_building"}}}
    repo.update_listing(l)
    _run(df.apply_note_evidence, lid)
    c = chips.chip_states(repo.get_listing(lid))["laundry"]
    assert c["state"] == "disputed" and c["tag"] is None                    # its label says so


def test_the_page_shows_the_tag_in_simple_and_the_quote_in_full(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    page = _get(f"/listings/{lid}")
    know = page[page.index("What we know about this unit"):page.index("</section>", page.index("What we know about this unit"))]
    assert '<span class="kn-tag" data-simple title="“6th floor walk up. No elevator.”">from the description</span>' in know
    assert '<span class="kn-ev" data-full>&ldquo;6th floor walk up. No elevator.&rdquo;</span>' in know
    assert '<span class="kn-cav kn-src" data-full>from the listing text</span>' in know
    assert "&#39;pet friendly&#39;" in know or "'pet friendly'" in know


def test_fees_read_from_the_description_carry_the_tag_and_keep_their_value(repo):
    _seed(repo)
    lid = _listing(repo, RICH)
    l = repo.get_listing(lid)
    assert l.security_deposit == 2000 and l.application_fee == 20
    tags = chips.fee_tags(l, repo.latest_score(lid))
    assert set(tags) == {"security_deposit", "application_fee"}
    assert tags["security_deposit"]["tag"] == "from the description"
    assert "Security deposit $2,000" in tags["security_deposit"]["title"]
    page = _get(f"/listings/{lid}")
    nums = page[page.index("The real numbers"):page.index("</section>", page.index("The real numbers"))]
    dep = re.search(r'<span class="k">Security deposit</span><span class="v">\$2,000</span>'
                    r'<span class="kn-tag cost-tag" title="[^"]*">from the description</span>', nums)
    assert dep and re.search(r'<span class="k">Application fee</span><span class="v">\$20</span>'
                             r'<span class="kn-tag cost-tag"', nums)
    _run(df.correct_fact, lid, "security_deposit", "confirm")
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    after = chips.fee_tags(repo.get_listing(lid), repo.latest_score(lid))
    assert after["security_deposit"]["tag"] == "confirmed" and after["application_fee"]["tag"] == "from the description"


def test_a_page_field_fee_or_a_stale_score_has_no_tag(repo):
    _seed(repo)
    lid = _add(repo, notes="", security_deposit=2500, application_fee=20)
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    assert chips.fee_tags(repo.get_listing(lid), repo.latest_score(lid)) == {}
    rich = _listing(repo, RICH)
    l = repo.get_listing(rich)
    score = repo.latest_score(rich)
    score.metrics["upfront_breakdown"]["security_deposit"] = 9999.0          # the score shows another amount
    assert "security_deposit" not in chips.fee_tags(l, score)
    assert chips.fee_tags(l, None) == {}


# --------------------------------------------------------------------------- #
#  Q21: Simple leaves out the wording meant for whoever captures listings       #
# --------------------------------------------------------------------------- #
FEES = ("Fee and deposit details aren't confirmed for this place yet, so the move-in cost below "
        "counts only what's known. Open the listing and use the capture bookmarklet to check the "
        "FARE-Act broker fee, security deposit, and no-fee status.")


def test_simple_flag_drops_capture_instructions_and_keeps_the_risk():
    s = chips.simple_flag({"message": FEES, "verify_hint": "Until then, treat the move-in total as partial."})
    assert s == {"message": "Fee and deposit details aren't confirmed for this place yet, so the move-in "
                            "cost below counts only what's known.",
                 "hint": "Until then, treat the move-in total as partial."}
    unknown = chips.simple_flag({"message": "Could not verify the 'X' deal-breaker — data missing.",
                                 "verify_hint": "Fill in this field to be sure."})
    assert unknown == {"message": "Could not verify the 'X' deal-breaker — data missing.", "hint": ""}
    disputed = chips.simple_flag({"message": "Disputed.",
                                  "verify_hint": "See 'What we read in the description' on the listing page."})
    assert disputed["hint"] == ""
    why = "Post-FARE Act, a landlord's agent generally can't charge you a broker fee."
    assert chips.simple_flag({"message": "Must-have not met.", "verify_hint": why})["hint"] == why
    only = chips.simple_flag({"message": "Use the capture bookmarklet.", "verify_hint": ""})
    assert only["message"] == "Use the capture bookmarklet."      # never an empty risk


def _sliced(page, needle):
    i = page.index(needle)
    return page[page.rindex("<span", 0, i):i]


def test_the_page_words_flags_and_the_fit_pill_for_each_view(repo):
    _seed(repo)
    lid = _add(repo, address="9 Unknown Fees St")          # no fee facts: fees_unverified + unknown deal-breakers
    services.score_and_store(repo, repo.get_listing(lid), log=False)
    with TestClient(__import__("nest.web.app", fromlist=["app"]).app) as c:
        page = c.get(f"/listings/{lid}", headers=HTML).text
        cards = c.get("/", headers=HTML).text
    assert 'data-full' in _sliced(page, "use the capture bookmarklet")
    assert 'data-full' in _sliced(page, "Fill in this field to be sure.")
    simple = page[page.index('class="flag-msg" data-simple'):]
    assert simple.index("counts only what&#39;s known.") < simple.index("</span>")
    assert "capture bookmarklet" not in simple[:simple.index("</span>")]
    assert '<span class="fit-sharpen" data-full> &middot; capture more to sharpen</span>' in page
    assert "capture more to sharpen" in cards                  # cards keep their prompt
