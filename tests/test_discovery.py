"""Discovery adapters (G2): stubs are honest leads — a discovery source must never
fabricate the decisive NYC fee / deposit / stabilization fields, and must degrade
gracefully (return []) without a key or on a provider error."""
from nest.sources import _http, available_discovery_sources, get_discovery_source
from nest.sources.brave import BraveDiscoverySource
from nest.sources.rentcast import RentCastDiscoverySource

_DECISIVE = ("is_no_fee", "tenant_broker_fee", "security_deposit", "application_fee", "is_rent_stabilized")


def test_discovery_registry_and_metadata():
    provs = {d.name: d for d in available_discovery_sources()}
    assert {"rentcast", "brave"} <= set(provs)
    assert provs["rentcast"].cost_tier == "free_tier" and provs["rentcast"].requires_key is True
    assert provs["brave"].cost_tier == "paid"
    assert isinstance(get_discovery_source("rentcast"), RentCastDiscoverySource)


def test_provider_unavailable_and_silent_without_key():
    rc = RentCastDiscoverySource()
    assert rc.available({}) is False
    assert rc.discover({"area": "astoria"}, {}) == []       # no key -> no crash, no results


def test_rentcast_stub_is_honest_and_price_filtered(monkeypatch):
    fake = [
        {"formattedAddress": "31-00 47th Ave, Astoria, NY 11101", "city": "Astoria",
         "price": 2800, "bedrooms": 1, "squareFootage": 620, "id": "a1"},
        {"formattedAddress": "5 Ave A, New York, NY 10009", "city": "Manhattan",
         "price": 5200, "bedrooms": 2, "id": "a2"},          # over price_max -> dropped
    ]
    monkeypatch.setattr(_http, "get_json", lambda url, headers=None, timeout=12: fake)
    stubs = RentCastDiscoverySource().discover(
        {"area": "astoria", "beds_min": 1, "price_max": 3200}, {"secret_rentcast_api_key": "k"})
    assert len(stubs) == 1
    s = stubs[0]
    assert s["rent"] == 2800 and s["bedrooms"] == 1 and s["unit_type"] == "1BR" and s["sqft"] == 620
    assert s["source"] == "rentcast"
    assert s["url"].startswith("https://www.google.com/search")   # find-and-capture link
    for k in _DECISIVE:
        assert k not in s                                    # NEVER fabricated by discovery (I2)


def test_rentcast_provider_error_returns_empty(monkeypatch):
    def boom(url, headers=None, timeout=12):
        raise OSError("network down")
    monkeypatch.setattr(_http, "get_json", boom)
    assert RentCastDiscoverySource().discover({"area": "astoria"}, {"secret_rentcast_api_key": "k"}) == []


def test_brave_stub_is_a_pure_lead(monkeypatch):
    fake = {"web": {"results": [
        {"title": "No-fee 1BR in Astoria", "url": "https://streeteasy.com/x", "description": "$2,800/mo no fee"},
        {"title": "dup", "url": "https://streeteasy.com/x", "description": "dup"},   # deduped by url
    ]}}
    monkeypatch.setattr(_http, "get_json", lambda url, headers=None, timeout=12: fake)
    stubs = BraveDiscoverySource().discover(
        {"area": "Astoria", "beds_min": 1, "price_max": 3000}, {"secret_brave_api_key": "k"})
    assert len(stubs) == 1
    s = stubs[0]
    assert s["url"] == "https://streeteasy.com/x" and s["source"] == "brave"
    assert "Brave" in s["notes"]
    for k in ("rent", "bedrooms", *_DECISIVE):
        assert k not in s                                    # no fields parsed from snippets (honesty)
