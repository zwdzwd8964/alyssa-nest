"""G15.2 — the photo-forward card (supersedes G15.1's interaction design).

Activating a list card re-proportions it IN PLACE to ~80/20 (photo / a persistent essentials strip)
and rotates ALL of the listing's photos in G15's interior-first order, looping.

THE BINDING I2 CONSTRAINT (the Human's own correction to a full-card takeover): **a pretty photo may
never cover a red flag** — the honesty marker, rent, address, area and the link persist through the
photo-forward state. Only real photos rotate (<2 => the card never activates); the outer box never
changes (no grid reflow); photos load progressively on activation; prefers-reduced-motion disables the
auto-rotation. Nothing here touches the score, the ranking, or G15's chips.
"""
import re
import shutil
import subprocess

import pytest
from starlette.testclient import TestClient

from nest import config, db, services
from nest.models import Listing
from nest.seed import default_preferences

_BASE_JS = "nest/web/templates/base.html"
_CSS = "nest/web/static/style.css"


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app
    with TestClient(app) as c:
        yield c


def _seed(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    repo.set_setting("budget_max", 3000)


def _add(repo, gallery=0, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    if gallery:
        conn = db.connect()
        for i in range(gallery):
            conn.execute(
                "INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
                "download_status, position, created_at) VALUES (?,?,?,?,?,?,?)",
                (l.id, "http://cdn/%d/%d.jpg" % (l.id, i), "gallery", None, "done", i, "now"))
        conn.commit(); conn.close()
    return l.id


# --- THE binding constraint: a photo may never cover a red flag (I2) ----------
def test_red_flag_and_essentials_never_recede_while_photo_forward():
    css = open(_CSS, encoding="utf-8").read()
    m = re.search(r"/\* Recede while photo-forward.*?\{ display: none; \}", css, re.S)
    assert m, "the photo-forward recede-list should exist"
    receded = m.group(0)
    for essential in (".lredflag", ".lprice", ".laddr", ".lspecs", ".ccount"):
        assert essential not in receded, essential + " must NEVER recede while photo-forward (I2)"
    for expected in (".lfit", ".chiprow", ".lseen"):        # fit / chips / coverage DO recede
        assert expected in receded


def test_red_flag_leads_the_strip_so_it_can_never_be_clipped_off():
    """The strip is a fixed ~20% with overflow:hidden and .lredflag naturally renders AFTER the
    address — so without an explicit order it would be the line clipped off the bottom: CSS-visible
    but visually covered by the photo. order:-1 makes that impossible."""
    css = open(_CSS, encoding="utf-8").read()
    assert ".lcard.photofwd .lredflag { order: -1;" in css
    assert "overflow: hidden" in re.search(r"\.lcard\.photofwd \.lbody \{[^}]*\}", css).group(0)


def test_a_red_flagged_card_renders_its_marker(repo, client):
    _seed(repo)
    _add(repo, gallery=3, address="Red Flag St", rent=2000, tenant_broker_fee=0, floor=6,
         walkup_or_elevator="walkup", attributes={"has_bedroom_window": True})   # trips a deal-breaker
    html = client.get("/?status=all").text
    assert 'class="lredflag"' in html          # the honesty marker is on the card the photo state keeps


# --- only real photos; <2 never activates ------------------------------------
def test_under_two_photos_never_activates(repo, client):
    _seed(repo)
    _add(repo, gallery=1, address="One St", rent=2000, tenant_broker_fee=0)
    html = client.get("/?status=all").text
    # a 1-photo card emits none of the multi-photo chrome the photo-forward preview needs to activate
    assert 'class="ccount"' not in html and 'class="cnav' not in html
    src = open(_BASE_JS, encoding="utf-8").read()
    assert "if (n < 2 || rotTimer) return;" in src          # ...and the JS gate refuses to rotate it


def test_thumbnail_only_stays_a_normal_card(repo, client):
    _seed(repo)
    _add(repo, gallery=0, address="Thumb St", rent=2000, tenant_broker_fee=0,
         attributes={"image": "http://x/t.jpg"})
    html = client.get("/?status=all").text
    assert "Cover photo only" in html and 'class="ccount"' not in html   # static, honest — nothing to rotate


# --- ALL photos (not a top-3 slice) + an honest n/N + no cap -----------------
def test_all_photos_render_uncapped_with_an_honest_counter(repo, client):
    _seed(repo)
    _add(repo, gallery=12, address="Twelve St", rent=2000, tenant_broker_fee=0)
    html = client.get("/?status=all").text
    assert html.count('class="cslide"') == 12               # uncapped: all 12 real photos are slides
    assert "/ 12<" in html or "1</span> / 12" in html       # the counter states the REAL total, not 8
    assert 'class="cdots"' not in html                      # >8 photos: the counter carries the position


def test_rotation_cycles_all_photos_not_a_top_three_slice():
    src = open(_BASE_JS, encoding="utf-8").read()
    assert "goTo((i + 1) % n)" in src                       # ALL photos, looping
    assert "Math.min(3, n)" not in src                      # the G15.1 top-3 slice is superseded


# --- perf: progressive on-activation load, never a whole-gallery burst -------
def test_photos_load_progressively_and_only_on_activation(repo, client):
    _seed(repo)
    _add(repo, gallery=12, address="Twelve St", rent=2000, tenant_broker_fee=0)
    html = client.get("/?status=all").text
    assert html.count("data-src=") == 11                    # 11 of 12 deferred: nothing but the cover loads
    src = open(_BASE_JS, encoding="utf-8").read()
    assert "loadSlide(0); loadSlide(1);" in src             # current + one ahead...
    assert "loadSlide((i + 1) % n);" in src                 # ...then stream the next as it advances
    assert "for (var k = 0; k < rotN; k++) loadSlide(k)" not in src   # never a burst preload


# --- no layout shift: the outer box is locked before re-proportioning --------
def test_card_height_is_locked_before_going_photo_forward():
    src = open(_BASE_JS, encoding="utf-8").read()
    # fractional, not offsetHeight: the grid's 1fr columns make the true height fractional, so a
    # ROUNDED lock would itself nudge the row the lock exists to protect.
    lock = src.index("card.style.height = card.getBoundingClientRect().height")
    add = src.index("card.classList.add('photofwd')")
    assert lock < add, "the height must be locked BEFORE .photofwd, or the grid reflows"
    assert "card.style.height = ''" in src                  # ...and released on exit


def test_resize_exits_photo_forward_rather_than_render_a_stale_lock():
    """The lock is measured once; a resize/rotation re-columns the grid and would leave the card
    pinned at a stale height — inverting the no-reflow invariant and clipping the strip."""
    src = open(_BASE_JS, encoding="utf-8").read()
    assert "photoFwdExits" in src and "orientationchange" in src
    assert "window.addEventListener('resize'" in src


def test_fold_recede_is_scoped_to_the_details_panel_not_the_photo_badge():
    """I2 regression: an unscoped '.fold' also matches the '<span class="lbadge fold">' duplicate-count
    badge overlaid on the PHOTO — hiding BOTH duplicate/conflict cues while the strip keeps rendering a
    contested rent as one confident number."""
    css = open(_CSS, encoding="utf-8").read()
    receded = re.search(r"/\* Recede while photo-forward.*?\{ display: none; \}", css, re.S).group(0)
    assert ".lcard.photofwd details.fold" in receded        # the panel only...
    assert ".lcard.photofwd .fold," not in receded          # ...never the photo badge


def test_reduced_motion_enters_photo_forward_but_refuses_autorotate():
    """A reduced-motion user still gets the photo-forward state; only the AUTO-rotation is refused — the
    state is entered BEFORE the reduce-motion return (never gated out after it)."""
    src = open(_BASE_JS, encoding="utf-8").read()
    enter = src.index("enterPhotoForward();                            // photo-forward even under")
    refuse = src.index("if (reduceMotion) return;")
    assert enter < refuse, "photo-forward is entered BEFORE the auto-rotate refusal"


def test_active_cue_is_keyed_on_the_state_not_on_rotating():
    """pauseRotate (arrows/swipe) clears .rotating while the card is still photo-forward — a cue keyed
    on .rotating would read 'off' on a card that is visibly still previewing. Post-Pick the shipped V2
    interaction has no button, so the cue lives on the n/N counter, keyed on the .photofwd STATE."""
    css = open(_CSS, encoding="utf-8").read()
    assert ".lcard.photofwd .ccount { background: var(--accent); }" in css   # cue keyed on the state...
    assert ".carousel.rotating .ccount" not in css                           # ...not on .rotating


def test_photo_forward_ratio_is_a_tunable_anchor():
    css = open(_CSS, encoding="utf-8").read()
    assert "--pf-photo: 80%" in css and "--pf-strip: 20%" in css
    assert "--pf-photo: 70%" in css                          # narrow fallback keeps the strip legible


# --- reduced motion + manual controls ----------------------------------------
def test_reduced_motion_never_auto_rotates():
    src = open(_BASE_JS, encoding="utf-8").read()
    assert "if (reduceMotion) return;" in src               # ...before any interval is armed
    assert "function pauseRotate" in src                     # manual moves still win over the preview


# --- the Human Picked V2; it is now the shipped default (V1 fossilized) --------
def test_v2_is_the_shipped_default_no_button(repo, client):
    """The Human's Pick: V2 (hover on desktop, tap on touch) is the card's default behavior — no query
    param needed. The V1 button variant is fossilized (evolution/G15.2-fossil-V1-button.md)."""
    _seed(repo)
    _add(repo, gallery=3, address="Multi St", rent=2000, tenant_broker_fee=0)
    html = client.get("/?status=all").text                                        # no preview= param
    assert 'data-preview="v2"' in html                                            # V2 ships as default...
    assert "Preview these photos" not in html and "previewtoggle" not in html     # ...V1 button + toggle gone


def test_rendered_inline_js_actually_parses(repo, client, tmp_path):
    """These tests only string-match the template JS — a syntax error would ship invisibly and kill the
    WHOLE page script (carousel, swipe, the local->CDN image fallback). Parse the rendered JS for real."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available to parse the inline JS")
    _seed(repo)
    _add(repo, gallery=3, address="JS St", rent=2000, tenant_broker_fee=0)
    scripts = re.findall(r"<script>(.*?)</script>", client.get("/?status=all").text, re.S)
    assert scripts, "the page should carry inline JS"
    p = tmp_path / "inline.js"
    p.write_text(max(scripts, key=len), encoding="utf-8")
    r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- boundary: presentation only ---------------------------------------------
def test_photo_forward_changes_no_listing_set_and_no_ranking(repo, client):
    _seed(repo)
    _add(repo, gallery=3, address="A St", rent=2000, tenant_broker_fee=0)
    _add(repo, gallery=0, address="B St", rent=2500, tenant_broker_fee=0)
    # display<->score red-line: the uncapped photo-forward hydration renders EXACTLY the scored eligible
    # listings — the mixed multi-photo (A) + thumbnail-only (B) set neither drops nor duplicates a card.
    n_listed = len(repo.list_listings())
    assert client.get("/?status=all").text.count('class="lcard') == n_listed and n_listed >= 2
    assert client.get("/top-picks").status_code == 200      # ranking surface untouched
