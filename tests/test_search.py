"""Search / discovery web routes + local filters (G2)."""
import pytest
from fastapi.testclient import TestClient

from nest import config
from nest.repository import Repository
from nest.sources import _http


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:   # startup seeds default preferences
        yield c


def test_search_page_renders_with_providers(client):
    r = client.get("/search")
    assert r.status_code == 200
    assert "Search for places" in r.text
    assert "RentCast" in r.text and "Brave" in r.text


def test_search_without_keys_adds_nothing_and_says_skipped(client):
    r = client.post("/search", data={"providers": ["rentcast", "brave"],
                                     "area": "astoria", "price_max": "3000"})
    assert r.status_code == 200
    assert "<strong>0</strong>" in r.text     # nothing added
    assert "skipped" in r.text                # providers skipped for lack of a key


def test_keys_saved_locally(client):
    client.post("/search/keys", data={"rentcast_api_key": "abc123"}, follow_redirects=False)
    assert Repository().get_settings().get("secret_rentcast_api_key") == "abc123"


def test_home_price_filter_narrows_local_listings(client):
    client.post("/dev/load-samples")   # Park Slope 3200, Union Sq 3600, East Village 2700
    r = client.get("/?price_max=3000")
    # Check the CARDS by their unique address (the neighborhood facet sidebar lists
    # every neighborhood regardless of the price filter, so assert on card-only text).
    assert "Ave A near E 7th St" in r.text          # East Village card present ($2,700)
    assert "7th Ave near 9th St" not in r.text       # Park Slope card filtered out ($3,200)
    assert "E 17th St" not in r.text                 # Union Sq card filtered out ($3,600)


def test_discovered_rentcast_stub_is_saved_unverified(monkeypatch, repo):
    from nest import services

    fake = [{"formattedAddress": "31-00 47th Ave, Astoria, NY 11101", "city": "Astoria",
             "price": 2800, "bedrooms": 1, "squareFootage": 600, "id": "a1"}]
    monkeypatch.setattr(_http, "get_json", lambda url, headers=None, timeout=12: fake)
    repo.set_setting("secret_rentcast_api_key", "k")

    summary = services.discover_and_stage(repo, ["rentcast"], {"area": "astoria", "price_max": 3200})
    assert summary["added"] == 1

    stub = next(l for l in repo.list_listings() if l.source == "rentcast")
    assert stub.rent == 2800 and stub.bedrooms == 1
    # The decisive fields were NOT fabricated by discovery.
    assert stub.is_no_fee is None and stub.security_deposit is None and stub.tenant_broker_fee is None
    # Its score carries the honesty flag so it can't masquerade as verified/cheap.
    score = repo.latest_score(stub.id)
    assert any(f["code"] == "fees_unverified" for f in score.flags)


def test_tristate_filters_exclude_unknown(repo):
    """G4 Track B: verified_only / rent_stabilized_only / max_deposit must treat
    NULL (unknown) as unknown — never sweep it into a positive OR a 'false' view."""
    from nest.models import Listing

    def add(**kw):
        listing = Listing(**kw)
        listing.id = repo.add_listing(listing)
        return listing.id

    verified = add(address="A", rent=3000, is_no_fee=True)                 # fee KNOWN
    stub = add(address="B", rent=3000)                                     # is_no_fee NULL (unknown)
    stab = add(address="C", rent=3000, is_no_fee=True, is_rent_stabilized=True)
    has_fee = add(address="E", rent=3000, is_no_fee=False, is_rent_stabilized=False)

    ver = {l.id for l in repo.query_listings(verified_only=True)}
    assert verified in ver and stab in ver and has_fee in ver
    assert stub not in ver                                                 # unknown excluded

    st = {l.id for l in repo.query_listings(rent_stabilized_only=True)}
    assert stab in st
    assert stub not in st and has_fee not in st                           # NULL and False both excluded

    dep = add(address="D", rent=3000, security_deposit=2000)
    md = {l.id for l in repo.query_listings(max_deposit=2500)}
    assert dep in md and stub not in md                                   # NULL deposit never passes


def test_brave_leads_are_not_saved(monkeypatch, repo):
    from nest import services

    fake = {"web": {"results": [{"title": "1BR Astoria", "url": "https://ex.com/a", "description": "nice"}]}}
    monkeypatch.setattr(_http, "get_json", lambda url, headers=None, timeout=12: fake)
    repo.set_setting("secret_brave_api_key", "k")

    summary = services.discover_and_stage(repo, ["brave"], {"area": "astoria"})
    assert summary["added"] == 0
    assert len(summary["leads"]) == 1 and summary["leads"][0]["url"] == "https://ex.com/a"
    assert repo.count_listings() == 0   # a lead is never saved as a scored listing
