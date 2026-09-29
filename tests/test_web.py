"""Web-route regression tests — lock in the heart-loop UI behavior."""
import pytest
from fastapi.testclient import TestClient

from nest import config


@pytest.fixture
def client():
    """A TestClient on a fresh DB; the context manager fires the startup seed."""
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        c.post("/dev/load-samples")
        yield c


def _columns(html: str) -> int:
    # G7 compare.html renders one .cmpcol header <th> per listing (the desktop table).
    return html.count('class="cmpcol')


def test_compare_handles_repeated_ids(client):
    # The listings form submits ?ids=1&ids=2&ids=3 (one per checkbox).
    r = client.get("/compare", params=[("ids", "1"), ("ids", "2"), ("ids", "3")])
    assert r.status_code == 200
    assert _columns(r.text) == 3


def test_compare_handles_comma_ids(client):
    r = client.get("/compare?ids=1,2")
    assert _columns(r.text) == 2


def test_feedback_invalid_kind_redirects_not_500(client):
    r = client.post("/listings/1/feedback", data={"kind": "bogus"}, follow_redirects=False)
    assert r.status_code == 303


def test_feedback_missing_listing_redirects_not_500(client):
    r = client.post("/listings/99999/feedback", data={"kind": "like"}, follow_redirects=False)
    assert r.status_code == 303


def test_valid_feedback_flows_back(client):
    r = client.post("/listings/1/feedback", data={"kind": "like", "reason": "great light"},
                    follow_redirects=False)
    assert r.status_code == 303 and "fb=ok" in r.headers["location"]


def test_all_pages_render(client):
    for path in ("/", "/intake", "/preferences", "/fossils", "/memory",
                 "/?status=all", "/?status=rejected"):
        assert client.get(path).status_code == 200


def test_paste_prefills_without_inventing_rent(client):
    # sqft-only paste must NOT fabricate a rent (honesty).
    r = client.post("/intake/paste", data={"text": "1,200 sq ft, near the L train, elevator"})
    assert r.status_code == 200
    assert 'name="rent" type="number" step="1" value=""' in r.text  # rent left blank
    assert 'name="sqft" type="number" value="1200"' in r.text        # sqft still parsed
