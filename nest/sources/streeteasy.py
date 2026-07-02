"""Map se_parser output (captured StreetEasy pages) onto Nest ``Listing`` fields.

Honesty (I2), made concrete for capture:
- A SEARCH card carries only what it shows (rent / beds / address / a "no fee"
  badge). The decisive fee / deposit / rent-stabilized fields are DETAIL-only and
  are left UNSET (None = unknown) until a detail page is captured — they compose
  with the G2 tri-state honesty foundation, so an un-enriched stub is flagged
  "unverified", never shown as a fabricated "no fee" or an understated cost.
- We refuse to read "has a fee" from the mere ABSENCE of a "no fee" badge on a
  search card: absence is unknown, not a fee. So a search card only ever sets
  ``is_no_fee = True`` (an affirmative badge), never False. A detail capture may
  set False, because that comes from the listing's own data.

Everything se_parser found that has no Nest column (baths, broker, geo, photo,
net-effective rent) is preserved in the flexible ``attributes`` bag.
"""
from __future__ import annotations

from . import se_parser


def _unit_type(beds):
    if beds is None:
        return None
    return "studio" if int(beds) == 0 else f"{int(beds)}BR"


def _laundry(value):
    if not value:
        return None
    t = str(value).lower()
    if "in unit" in t or "in-unit" in t or ("washer" in t and "dryer" in t):
        return "in_unit"
    if "building" in t or "on-site" in t or "on site" in t:
        return "in_building"
    if "no laundry" in t:
        return "none"
    return None


def map_parsed(p: dict) -> dict:
    """One se_parser listing dict -> a Nest ``Listing`` field dict (partial)."""
    kind = p.get("capture_kind")
    fields: dict = {"source": "streeteasy"}
    attrs: dict = {}

    # --- identity / basics ---
    for src, dst in (("url", "url"), ("address", "address"), ("neighborhood", "neighborhood")):
        if p.get(src):
            fields[dst] = str(p[src])
    if p.get("rent") is not None:
        fields["rent"] = float(p["rent"])
    beds = p.get("beds")
    if beds is not None:
        fields["bedrooms"] = float(beds)
        ut = _unit_type(beds)
        if ut:
            fields["unit_type"] = ut
    if p.get("sqft") is not None:
        fields["sqft"] = int(p["sqft"])
    if p.get("floor") is not None:
        fields["floor"] = int(p["floor"])
    if p.get("utilities"):
        fields["utilities_included"] = str(p["utilities"])
    if p.get("description"):
        fields["notes"] = str(p["description"])[:2000]

    laundry = _laundry(p.get("laundry"))
    if laundry:
        fields["laundry"] = laundry
    if p.get("subway"):
        subs = p["subway"] if isinstance(p["subway"], list) else [p["subway"]]
        joined = ", ".join(str(s) for s in subs[:4] if s)
        if joined:
            fields["nearest_subway"] = joined

    # --- no-fee / broker fee (the honesty-critical part) ---
    nf = p.get("is_no_fee")
    if nf is True:                       # an affirmative "no fee" (badge or detail field)
        fields["is_no_fee"] = True
        fields["tenant_broker_fee"] = 0.0
    elif nf is False and kind == "detail":   # only a DETAIL page may assert "has fee"
        fields["is_no_fee"] = False
    # (a search card with no "no fee" badge -> is_no_fee stays unset = unknown)

    bf = p.get("tenant_broker_fee")
    if bf is not None:                   # detail-only: a concrete fee amount
        fields["tenant_broker_fee"] = float(bf)
        if float(bf) > 0:
            fields["is_no_fee"] = False

    # --- other decisive detail fields (detail-only; unknown stays unset) ---
    if p.get("deposit") is not None:
        fields["security_deposit"] = float(p["deposit"])
    if p.get("is_rent_stabilized") is not None:
        fields["is_rent_stabilized"] = bool(p["is_rent_stabilized"])

    # --- amenities -> known Nest attribute flags / columns ---
    for a in (p.get("amenities") or []):
        al = str(a).lower()
        if "dishwasher" in al:
            attrs["dishwasher"] = True
        if "elevator" in al:
            fields.setdefault("walkup_or_elevator", "elevator")
        if "washer" in al and "dryer" in al and "laundry" not in fields:
            fields["laundry"] = "in_unit"

    # --- soft signals with no Nest column -> attributes bag ---
    for src, dst in (("baths", "baths"), ("listed_by", "listed_by"),
                     ("featured", "featured"), ("image", "image"),
                     ("lat", "lat"), ("lng", "lng"),
                     ("net_effective_rent", "net_effective_rent"),
                     ("capture_kind", "capture_kind"), ("property_type", "property_type")):
        v = p.get(src)
        if v is not None:
            attrs[dst] = v
    if p.get("amenities"):
        attrs["amenities"] = list(p["amenities"])[:60]

    if attrs:
        fields["attributes"] = attrs
    return fields


def parse_and_map(html: str, url: str, kind: str = "auto") -> list:
    """Parse a captured StreetEasy page and map every listing onto Nest fields.
    SEARCH page -> many dicts; DETAIL page -> one. Never raises (se_parser
    swallows parse errors and returns [])."""
    return [map_parsed(p) for p in se_parser.parse_page(html, url, kind)]
