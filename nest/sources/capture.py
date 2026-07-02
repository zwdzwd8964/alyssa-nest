"""Browser-assisted capture: turn a page Alyssa is viewing into a listing.

A small bookmarklet (served from the intake page) runs in the context of the
listing page she already has open — logged in, viewing it as a normal human — and
posts the page's structured data to Nest. This is the amended data pathway (North
Star M3; the former immutable I4 was removed in v1.2): active acquisition within a
lawful, non-abusive floor. It does no
crawling, defeats no anti-bot measure, and only ever acts on a page she chose to
open.

Major platforms (StreetEasy, Zillow, Apartments.com, …) embed schema.org JSON-LD,
which parses far more reliably than free text. We read that first, then fall back
to the paste heuristics for anything the structured data didn't cover. As always,
unknown fields are left blank — never invented (honesty, I2).
"""
from __future__ import annotations

import json

from .base import ListingSource
from .paste import PasteParseSource

# schema.org @types that indicate a place/offer worth reading.
_LISTING_TYPES = {
    "apartment", "residence", "singlefamilyresidence", "house", "product",
    "realestatelisting", "offer", "rentaction", "accommodation", "place",
}

# amenityFeature name -> how it maps onto our fields.
_AMENITY_LAUNDRY_IN_UNIT = ("in-unit laundry", "washer/dryer", "washer / dryer", "in unit laundry")
_AMENITY_LAUNDRY_BUILDING = ("laundry in building", "laundry room", "on-site laundry", "shared laundry")


def _iter_nodes(obj):
    """Yield every dict node in an arbitrarily nested JSON-LD structure."""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _iter_nodes(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_nodes(item)


def _as_float(value):
    try:
        if value in (None, ""):
            return None
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def _node_types(node: dict) -> set:
    t = node.get("@type")
    if isinstance(t, list):
        return {str(x).lower() for x in t}
    if t:
        return {str(t).lower()}
    return set()


def _price_from(node: dict):
    """Pull a rent-like price from a node's price/offers."""
    if node.get("price") is not None:
        p = _as_float(node.get("price"))
        if p:
            return p
    offers = node.get("offers")
    for off in (offers if isinstance(offers, list) else [offers]):
        if isinstance(off, dict):
            p = _as_float(off.get("price") or off.get("lowPrice"))
            if p:
                return p
    return None


def _from_jsonld(jsonld_raw: str) -> dict:
    """Extract listing fields from the page's JSON-LD blocks (best-effort)."""
    if not jsonld_raw:
        return {}
    # The bookmarklet sends a JSON array of the raw <script> contents.
    try:
        blocks = json.loads(jsonld_raw)
    except (TypeError, ValueError):
        blocks = [jsonld_raw]
    if isinstance(blocks, str):
        blocks = [blocks]

    fields: dict = {}
    attributes: dict = {}

    for block in blocks:
        try:
            data = json.loads(block) if isinstance(block, str) else block
        except (TypeError, ValueError):
            continue
        for node in _iter_nodes(data):
            if not isinstance(node, dict):
                continue
            types = _node_types(node)
            looks_like_listing = bool(types & _LISTING_TYPES) or "offers" in node or "price" in node
            if not looks_like_listing:
                continue

            # Rent
            if "rent" not in fields:
                price = _price_from(node)
                if price and 300 <= price <= 60000:
                    fields["rent"] = price

            # Title
            if not fields.get("title") and isinstance(node.get("name"), str):
                fields["title"] = node["name"].strip()

            # Address
            addr = node.get("address")
            if isinstance(addr, dict):
                if not fields.get("address") and addr.get("streetAddress"):
                    fields["address"] = str(addr["streetAddress"]).strip()
                if not fields.get("neighborhood") and addr.get("addressLocality"):
                    fields["neighborhood"] = str(addr["addressLocality"]).strip()

            # Bedrooms / unit type
            if "bedrooms" not in fields:
                beds = node.get("numberOfBedrooms")
                if beds is None:
                    beds = node.get("numberOfRooms")
                bf = _as_float(beds)
                if bf is not None:
                    fields["bedrooms"] = bf
                    fields["unit_type"] = "studio" if bf == 0 else f"{int(bf)}BR"

            # Floor size
            if "sqft" not in fields:
                fs = node.get("floorSize")
                val = fs.get("value") if isinstance(fs, dict) else fs
                sf = _as_float(val)
                if sf and sf > 100:
                    fields["sqft"] = int(sf)

            # Amenities
            amenities = node.get("amenityFeature")
            for am in (amenities if isinstance(amenities, list) else [amenities]):
                if not isinstance(am, dict):
                    continue
                name = str(am.get("name", "")).strip().lower()
                if not name:
                    continue
                if any(k in name for k in _AMENITY_LAUNDRY_IN_UNIT):
                    fields.setdefault("laundry", "in_unit")
                elif any(k in name for k in _AMENITY_LAUNDRY_BUILDING):
                    fields.setdefault("laundry", "in_building")
                if "dishwasher" in name:
                    attributes.setdefault("dishwasher", True)
                if "elevator" in name:
                    fields.setdefault("walkup_or_elevator", "elevator")

    if attributes:
        fields["attributes"] = attributes
    return fields


class BrowserCaptureSource(ListingSource):
    name = "browser_capture"
    label = "Browser one-click capture"

    def build(self, raw: dict) -> dict:
        url = (raw.get("url") or "").strip()
        title = (raw.get("title") or "").strip()
        text = raw.get("text") or ""

        # Text heuristics first (lower precedence), then structured JSON-LD wins.
        text_fields = PasteParseSource().build({"text": text}) if text.strip() else {}
        text_fields.pop("source", None)
        text_fields.pop("notes", None)
        ld_fields = _from_jsonld(raw.get("jsonld") or "")

        merged: dict = dict(text_fields)
        # Merge attributes from both without clobbering.
        attrs = {}
        attrs.update(text_fields.get("attributes", {}) or {})
        attrs.update(ld_fields.get("attributes", {}) or {})
        # Scalar JSON-LD fields override text-derived ones.
        for k, v in ld_fields.items():
            if k == "attributes":
                continue
            if v not in (None, ""):
                merged[k] = v
        if attrs:
            merged["attributes"] = attrs

        merged["source"] = self.name
        if url:
            merged["url"] = url
        if title and not merged.get("title"):
            merged["title"] = title
        # Keep the captured page text as notes so nothing is lost; trim for storage.
        if text.strip():
            merged["notes"] = text.strip()[:4000]
        return merged
