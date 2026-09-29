"""G3 — StreetEasy capture toolkit: se_parser mapping honesty + search->detail
enrichment + the /capture ingestion route. Captures are pages the human loaded in
their own browser (never fetched by code); a search page yields unverified stubs,
a detail page fills the decisive fee fields."""
import pytest
from fastapi.testclient import TestClient

from nest import config, services
from nest.repository import Repository
from nest.sources.streeteasy import map_parsed

# --- HTML fixtures (shaped like the real StreetEasy DOM se_parser reads) -----
SEARCH_HTML = """<html><body>
<div data-testid="listing-card">
  <div class="ListingDescription-module__title">Apartment in Astoria</div>
  <a class="addressTextAction" href="https://streeteasy.com/building/x-astoria/2a?feed=1">31-00 47th Ave</a>
  <div class="PriceInfo-module__priceRow">$2,950</div>
  <div class="BedsBathsSqft-module__item">1 bed</div>
  <div class="BedsBathsSqft-module__item">1 bath</div>
</div>
</body></html>"""

# A detail page for the SAME unit, carrying the decisive fee fields in __NEXT_DATA__.
DETAIL_HTML = """<html><body>
<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"listing":{"askingRent":2950,"noFee":true,"securityDeposit":2950,
"bedroomCount":1,"bathroomCount":1,"address":{"streetAddress":"31-00 47th Ave"},
"isRentStabilized":false}}}}
</script>
</body></html>"""

UNIT_URL = "https://streeteasy.com/building/x-astoria/2a"


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


# --- mapping honesty ---------------------------------------------------------
def test_search_card_without_nofee_badge_leaves_fee_unknown():
    # A search card with no "no fee" badge must NOT assert is_no_fee=False.
    mapped = map_parsed({"capture_kind": "search", "url": UNIT_URL, "rent": 2950,
                         "beds": 1, "is_no_fee": False})
    assert "is_no_fee" not in mapped           # absence of a badge = unknown, not a fee
    assert "security_deposit" not in mapped and "tenant_broker_fee" not in mapped


def test_detail_no_fee_maps_to_confirmed_no_fee_and_zero_broker():
    mapped = map_parsed({"capture_kind": "detail", "url": UNIT_URL, "rent": 2950,
                         "is_no_fee": True, "deposit": 2950, "is_rent_stabilized": False})
    assert mapped["is_no_fee"] is True and mapped["tenant_broker_fee"] == 0.0
    assert mapped["security_deposit"] == 2950.0 and mapped["is_rent_stabilized"] is False


def test_detail_with_broker_fee_marks_has_fee():
    mapped = map_parsed({"capture_kind": "detail", "url": UNIT_URL, "tenant_broker_fee": 3000})
    assert mapped["tenant_broker_fee"] == 3000.0 and mapped["is_no_fee"] is False


# --- ingest: search -> unverified stub, detail -> enriches to verified -------
def test_search_capture_creates_unverified_stub_then_detail_enriches(client):
    r = Repository()

    s = services.ingest_capture(r, UNIT_URL, "Astoria search", "search", SEARCH_HTML)
    assert s["added"] == 1 and s["parsed"] == 1
    stub = r.get_listing_by_url(UNIT_URL)
    assert stub is not None and stub.rent == 2950 and stub.bedrooms == 1
    assert stub.is_no_fee is None and stub.security_deposit is None   # unverified
    assert any(f["code"] == "fees_unverified" for f in r.latest_score(stub.id).flags)

    # Now capture the detail page for the SAME url -> enrich (never a duplicate).
    d = services.ingest_capture(r, UNIT_URL, "Astoria detail", "detail", DETAIL_HTML)
    assert d["added"] == 0 and d["enriched"] == 1
    assert r.count_listings() == 1                          # enriched in place, not duplicated
    enriched = r.get_listing_by_url(UNIT_URL)
    assert enriched.is_no_fee is True and enriched.security_deposit == 2950
    assert "fees_unverified" not in {f["code"] for f in r.latest_score(enriched.id).flags}


# --- the /capture route + CORS ----------------------------------------------
def test_capture_route_ingests_json(client):
    resp = client.post("/capture", json={"url": UNIT_URL, "title": "s", "kind": "search",
                                         "html": SEARCH_HTML})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True and body["added"] == 1


def test_capture_cors_for_streeteasy_origin(client):
    resp = client.post("/capture", json={"url": UNIT_URL, "kind": "search", "html": SEARCH_HTML},
                       headers={"Origin": "https://streeteasy.com"})
    assert resp.headers.get("access-control-allow-origin") == "https://streeteasy.com"
    pre = client.options("/capture", headers={"Origin": "https://streeteasy.com"})
    assert pre.status_code == 204
    assert pre.headers.get("access-control-allow-private-network") == "true"
