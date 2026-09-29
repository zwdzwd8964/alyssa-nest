"""G15.3 follow-up — an honest partial move-in wherever a total is shown.

The scorer's upfront total sums only the KNOWN parts (an unknown deposit or fee is left out,
never counted as $0), so a partial total reads falsely cheap. Compare already marks it; the list
card and the listing page now apply the SAME rule (app._upfront_view, exposed to templates as
``upfront_view``): a total that is not complete reads "+?" with "some costs unknown — may be
higher", and a score stored before completeness was recorded is re-derived, never assumed
complete. (Top Picks, the map popup and the welcome teaser show no move-in total.)
"""
import re

import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.models import Listing
from nest.repository import Repository


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("NEST_ACCESS_TOKEN", raising=False)
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web import app as appmod
    with TestClient(appmod.app) as c:
        yield c


def _add(repo, address, rent=None, score=True, **kw):
    l = Listing(address=address, rent=rent, **kw)
    l.id = repo.add_listing(l)
    if score:
        services.score_and_store(repo, l, log=False)
    return l.id


def _lupfront(html, address):
    """The move-in line of the card whose address link reads ``address``."""
    card = html.split(f">{address}</a>", 1)[1].split("</article>", 1)[0]
    m = re.search(r'<div class="lupfront[^"]*"[^>]*>.*?</div>', card, re.S)
    return m.group(0) if m else None


def test_list_card_marks_a_partial_move_in(client):
    r = Repository()
    _add(r, "1 Partial Street", 2000, application_fee=20, tenant_broker_fee=0)          # deposit unknown
    _add(r, "2 Complete Street", 3000, security_deposit=3000, application_fee=20, tenant_broker_fee=0)
    html = client.get("/?status=all").text
    partial = _lupfront(html, "1 Partial Street")
    assert partial and "$2,020" in partial and "+?" in partial
    assert "some costs unknown — may be higher" in partial and "deposit unknown" in partial
    assert 'class="lupfront partial"' in partial
    complete = _lupfront(html, "2 Complete Street")
    assert complete and "$6,020" in complete and "+?" not in complete and "partial" not in complete


def test_list_card_is_strict_on_an_old_score_without_completeness(client):
    from nest.models import Score

    r = Repository()
    lid = _add(r, "3 Old Score Street", 2000, score=False, application_fee=20, tenant_broker_fee=0)
    r.save_score(Score(listing_id=lid, total=60.0, blocked=False, breakdown=[], flags=[],
                       metrics={"upfront_cost": 2020}, engine_version="weighted_rule_v0"))
    line = _lupfront(client.get("/?status=all").text, "3 Old Score Street")
    assert line and "+?" in line                                          # re-derived, never assumed complete
    detail = client.get(f"/listings/{lid}").text
    assert "$2,020" in detail and "+?</sup>" in detail


def test_listing_page_marks_a_partial_move_in_and_not_a_complete_one(client):
    r = Repository()
    p = _add(r, "4 Partial Street", 2000, application_fee=20)                           # deposit + broker fee unknown
    c = _add(r, "5 Complete Street", 3000, security_deposit=3000, application_fee=20, tenant_broker_fee=0)
    ph = client.get(f"/listings/{p}").text
    assert "+?</sup>" in ph and "deposit, broker fee" in ph
    ch = client.get(f"/listings/{c}").text
    assert "Move-in (upfront)" in ch and "$6,020" in ch
    assert "+?</sup>" not in ch.split("Move-in (upfront)", 1)[1].split("First month", 1)[0]


def test_upfront_view_names_the_missing_parts():
    from nest.scoring.base import ScoreResult
    from nest.web.app import _upfront_view, templates

    assert templates.env.globals["upfront_view"] is _upfront_view
    v = _upfront_view(Listing(rent=2000, application_fee=20),
                      ScoreResult(total=60, blocked=False, metrics={
                          "upfront_cost": 2020, "upfront_complete": False,
                          "upfront_breakdown": {"unknown_components": ["security_deposit", "broker_fee"]}}))
    assert v["complete"] is False and v["named"] == ["deposit", "broker fee"]
    done = _upfront_view(Listing(rent=2000), ScoreResult(total=60, blocked=False, metrics={
        "upfront_cost": 4000, "upfront_complete": True, "upfront_breakdown": {"unknown_components": []}}))
    assert done["complete"] is True and done["named"] == [] and done["hint"] == ""
