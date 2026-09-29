"""G15.1 — hover/tap to auto-rotate a listing's photos on the list page (point release on G15).

Presentation-only, $0, reuses G15's list-card gallery + interior-first order. Both variants ship
runnable for the Human's Pick: V1 (a button) and V2 (hover on desktop, tap on touch). Honesty: only
real photos rotate (a <2-photo card stays static with no affordance — never padded / fabricated); the
non-cover photos load on ACTIVATION only (deferred data-src); nothing here touches the score, the
ranking, or G15's chips.
"""
import re

import pytest
from starlette.testclient import TestClient

from nest import config, db, services
from nest.models import Listing
from nest.seed import default_preferences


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


def _card(repo, gallery):
    """A multi-photo listing so its card carousel is rotatable."""
    _seed(repo)
    return _add(repo, gallery=gallery, address="Multi St", rent=2000, tenant_broker_fee=0)


# --- the Human Picked V2: it is the shipped default; V1 (button) + the try-each toggle are fossilized -
# (see evolution/G15.2-fossil-V1-button.md). G15.1's interaction design was itself superseded by G15.2.
def test_default_card_ships_v2_hover_tap_no_button(repo, client):
    _card(repo, gallery=3)
    html = client.get("/?status=all").text                                # no preview= param needed
    assert 'data-preview="v2"' in html                                    # V2 ships as the default...
    assert "Preview these photos" not in html                             # ...and the V1 button is gone
    # (its aria-label/title — a real regression guard, unlike the now-globally-absent .rotbtn selector)


def test_the_try_each_preview_toggle_is_gone_after_the_pick(repo, client):
    """The tournament try-each toggle (previewtoggle) existed only so the Human could compare V1 vs V2.
    The Pick is made — it must not linger in the shipped UI."""
    _card(repo, gallery=3)
    html = client.get("/?status=all").text
    assert "previewtoggle" not in html and "preview=v1" not in html


# --- only real photos rotate; <2 photos stays static (no fabrication) ----------
def test_single_gallery_photo_has_no_rotate_affordance(repo, client):
    _seed(repo)
    _add(repo, gallery=1, address="One Photo St", rent=2000, tenant_broker_fee=0)
    html = client.get("/?status=all").text
    # a <2-photo card emits NONE of the multi-photo chrome the photo-forward preview needs to activate
    # (.ccount / .cnav / .cdots all live behind {% if row.photos|length > 1 %}) — nothing to rotate,
    # so no fabricated frame. (Asserting the rendered chrome is absent, not the now-dead .rotbtn selector.)
    assert 'class="ccount"' not in html and 'class="cnav' not in html and 'class="cdots"' not in html
    # ...and the JS gate refuses to rotate a <2-photo carousel
    assert "if (n < 2 || rotTimer) return;" in open("nest/web/templates/base.html", encoding="utf-8").read()


def test_thumbnail_only_has_no_rotate_affordance(repo, client):
    _seed(repo)
    _add(repo, gallery=0, address="Thumb St", rent=2000, tenant_broker_fee=0,
         attributes={"image": "http://x/t.jpg"})
    html = client.get("/?status=all").text
    assert "Cover photo only" in html and 'class="ccount"' not in html      # static, honest — nothing to rotate


def test_slide_count_equals_real_photo_count_never_padded(repo, client):
    _card(repo, gallery=4)
    html = client.get("/?status=all").text
    assert html.count('class="cslide"') == 4        # exactly the real photos, no placeholder padding


# --- criterion 3: non-cover photos load on activation only (deferred src) ------
def test_non_cover_photos_are_deferred_until_activation(repo, client):
    _card(repo, gallery=3)
    html = client.get("/?status=all").text
    assert 'data-src="http://cdn' in html            # non-cover carry a deferred data-src...
    assert html.count("data-src=") == 2              # ...exactly the 2 non-cover slides of a 3-photo card
    # the cover photo is NOT deferred (loads eagerly as the visible card image)
    assert 'src="http://cdn/%d/0.jpg"' % repo.list_listings()[0].id in html or "eager" in html


# --- the interaction respects reduced-motion + keeps manual controls (code guard) ---
def test_rotation_js_respects_reduced_motion_and_defers_load():
    src = open("nest/web/templates/base.html", encoding="utf-8").read()
    assert "prefers-reduced-motion" in src and "reduceMotion" in src   # motion opt-out honored
    assert "function loadSlide" in src and "function startRotate" in src


def test_manual_navigation_wins_over_the_preview():
    """Regressions the adversarial review caught: (a) a manual arrow/swipe must not be yanked back by
    the next rotate tick (arrows live inside .carousel and are only visible while hovering = while
    rotating); (b) a touch SWIPE must not ALSO toggle rotation — stopPropagation does not stop a
    sibling listener on the same node."""
    src = open("nest/web/templates/base.html", encoding="utf-8").read()
    assert "function pauseRotate" in src
    assert src.count("pauseRotate(); go(") >= 3          # both arrows + the swipe pause before moving
    assert "stopImmediatePropagation" in src             # a swipe cancels the sibling tap-toggle listener


# --- boundary: the photo-forward preview is pure presentation, changes nothing else --
def test_photo_forward_is_display_only_never_changes_the_listing_set(repo, client):
    _card(repo, gallery=2)
    _add(repo, gallery=0, address="Second St", rent=2500, tenant_broker_fee=0)
    # display<->score red-line: the uncapped photo-forward hydration must render EXACTLY the scored
    # eligible listings — never dropping or duplicating one. Assert against the repo's set directly
    # (there is no longer an off/v2 variant to compare a page to itself against).
    n_listed = len(repo.list_listings())
    html = client.get("/?status=all").text
    assert html.count('class="lcard') == n_listed and n_listed >= 2
    assert client.get("/top-picks").status_code == 200   # ranking surface untouched (no preview param there)
