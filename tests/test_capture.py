"""Browser-assisted capture source — JSON-LD parsing + honest fallbacks."""
import json

from nest.sources import get_source
from nest.sources.capture import BrowserCaptureSource

# A trimmed schema.org Apartment block of the kind StreetEasy/Zillow embed.
JSONLD = json.dumps([
    json.dumps({
        "@context": "https://schema.org",
        "@type": "Apartment",
        "name": "Sunny 1BR in Park Slope",
        "numberOfBedrooms": 1,
        "floorSize": {"@type": "QuantitativeValue", "value": 650, "unitCode": "FTK"},
        "address": {"@type": "PostalAddress", "streetAddress": "123 7th Ave",
                    "addressLocality": "Park Slope", "addressRegion": "NY"},
        "amenityFeature": [
            {"@type": "LocationFeatureSpecification", "name": "Dishwasher", "value": True},
            {"@type": "LocationFeatureSpecification", "name": "Elevator", "value": True},
            {"@type": "LocationFeatureSpecification", "name": "Laundry in building", "value": True},
        ],
        "offers": {"@type": "Offer", "price": "3200", "priceCurrency": "USD"},
    })
])


def test_registered():
    assert isinstance(get_source("browser_capture"), BrowserCaptureSource)


def test_jsonld_extracts_core_fields():
    fields = BrowserCaptureSource().build({
        "url": "https://streeteasy.com/building/x/unit",
        "title": "Listing page",
        "jsonld": JSONLD,
        "text": "",
    })
    assert fields["rent"] == 3200
    assert fields["bedrooms"] == 1 and fields["unit_type"] == "1BR"
    assert fields["sqft"] == 650
    assert fields["address"] == "123 7th Ave"
    assert fields["neighborhood"] == "Park Slope"
    assert fields["laundry"] == "in_building"
    assert fields["walkup_or_elevator"] == "elevator"
    assert fields["attributes"]["dishwasher"] is True
    assert fields["source"] == "browser_capture"
    assert fields["url"].startswith("https://streeteasy.com")


def test_text_fallback_fills_gaps_without_overriding_jsonld():
    # No JSON-LD price, but the visible text says the rent and that it's no-fee.
    fields = BrowserCaptureSource().build({
        "url": "https://example.com/x",
        "jsonld": json.dumps([json.dumps({
            "@type": "Apartment", "name": "A place",
            "address": {"streetAddress": "5 Ave A"},
        })]),
        "text": "No fee. $2,800/mo. Rent stabilized. 6 min walk to the L train.",
    })
    assert fields["rent"] == 2800            # from text
    assert fields["is_no_fee"] is True       # from text
    assert fields["is_rent_stabilized"] is True
    assert fields["address"] == "5 Ave A"    # from JSON-LD


def test_honesty_no_data_stays_blank():
    fields = BrowserCaptureSource().build({"url": "https://x", "jsonld": "", "text": "Just some prose."})
    # No confident fields → nothing fabricated (rent/bedrooms absent).
    assert "rent" not in fields
    assert "bedrooms" not in fields


def test_malformed_jsonld_does_not_crash():
    fields = BrowserCaptureSource().build({"url": "", "jsonld": "not json{", "text": ""})
    assert fields["source"] == "browser_capture"
