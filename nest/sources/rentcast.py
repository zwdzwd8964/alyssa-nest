"""RentCast discovery adapter (North Star M3).

RentCast is the one lawful, first-party, self-serve, free-tier listings API the
G2 research verified for NYC rentals (its ToU explicitly permits local storage).
It is a DISCOVERY-ONLY "half source": it returns rent / beds / address but NONE of
Nest's decisive NYC fields (no broker-fee / no-fee / deposit / rent-stabilized),
and no origin listing URL. So every stub leaves the fee fields UNSET (None =
unknown — honesty, I2) and carries an address-based "find & capture" search link
instead; the user opens the real page and captures the fee truth with the bookmarklet.

Free tier: 50 requests/month. This adapter runs only on an explicit user search,
caps results and per-search requests, and post-filters price locally (the endpoint
keys on city / zip / beds, not a price range).
"""
from __future__ import annotations

import urllib.parse

from ..config import get_secret
from . import _http
from .base import DiscoverySource

RENTCAST_URL = "https://api.rentcast.io/v1/listings/rental/long-term"

# RentCast keys on city / zip / geo, not NYC neighborhood names. A small local
# lookup turns a named area into zip codes; an unknown area falls back to a
# city-wide "New York, NY" search. Extend freely (mutable).
NEIGHBORHOOD_ZIPS = {
    "astoria": ["11102", "11103", "11105", "11106"],
    "long island city": ["11101", "11109"],
    "park slope": ["11215", "11217"],
    "williamsburg": ["11211", "11249"],
    "bushwick": ["11206", "11221", "11237"],
    "bedford-stuyvesant": ["11205", "11216", "11221", "11233"],
    "bed-stuy": ["11205", "11216", "11221", "11233"],
    "crown heights": ["11213", "11225", "11238"],
    "east village": ["10003", "10009"],
    "west village": ["10014"],
    "lower east side": ["10002"],
    "harlem": ["10026", "10027", "10030", "10037", "10039"],
    "washington heights": ["10032", "10033", "10040"],
    "upper east side": ["10021", "10028", "10065", "10075"],
    "upper west side": ["10023", "10024", "10025"],
    "chelsea": ["10001", "10011"],
    "gramercy": ["10010", "10016"],
    "greenpoint": ["11222"],
    "sunnyside": ["11104"],
    "jackson heights": ["11372"],
    "flushing": ["11354", "11355"],
    "fort greene": ["11205", "11217"],
    "prospect heights": ["11238"],
    "midtown": ["10018", "10019", "10036"],
}


def _to_float(value):
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value):
    f = _to_float(value)
    return None if f is None else int(f)


def _clamp_int(value, default, lo, hi):
    i = _to_int(value)
    if i is None:
        i = default
    return max(lo, min(hi, i))


class RentCastDiscoverySource(DiscoverySource):
    name = "rentcast"
    label = "RentCast — structured NYC listings"
    cost_tier = "free_tier"
    requires_key = True
    key_name = "rentcast_api_key"

    def discover(self, criteria: dict, settings: dict) -> list:
        key = get_secret(self.key_name, settings)
        if not key:
            return []
        headers = {"X-Api-Key": key, "Accept": "application/json"}
        limit = _clamp_int(criteria.get("limit"), default=25, lo=1, hi=50)

        base_params = {"city": "New York", "state": "NY", "status": "Active", "limit": str(limit)}
        beds = _to_int(criteria.get("beds_min"))
        if beds is not None:
            base_params["bedrooms"] = str(beds)

        zips = self._zips_for(criteria.get("area"))
        # City-wide when no zip match, else at most 3 zips (protect the free tier).
        targets = zips[:3] if zips else [None]
        rows: list = []
        for zip_code in targets:
            params = dict(base_params)
            if zip_code:
                params.pop("city", None)
                params.pop("state", None)
                params["zipCode"] = zip_code
            url = RENTCAST_URL + "?" + urllib.parse.urlencode(params)
            try:
                data = _http.get_json(url, headers=headers)
            except Exception:
                continue  # a provider hiccup must never crash the user's search
            if isinstance(data, list):
                rows.extend(data)
        return self._to_stubs(rows, criteria)

    # -- helpers ------------------------------------------------------------
    def _zips_for(self, area):
        if not area:
            return []
        return NEIGHBORHOOD_ZIPS.get(str(area).strip().lower(), [])

    def _to_stubs(self, rows: list, criteria: dict) -> list:
        pmin = _to_float(criteria.get("price_min"))
        pmax = _to_float(criteria.get("price_max"))
        seen = set()
        stubs = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            rent = _to_float(row.get("price"))
            if rent is not None:
                if pmin is not None and rent < pmin:
                    continue
                if pmax is not None and rent > pmax:
                    continue
            address = (row.get("formattedAddress") or row.get("addressLine1") or "").strip()
            dedup_key = address.lower() or str(row.get("id") or id(row))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            stub = {
                "source": self.name,
                "address": address,
                "neighborhood": (row.get("city") or "").strip() or (criteria.get("area") or ""),
                "notes": "Discovered via RentCast (advertised listing). Open the page and capture it "
                         "to confirm the FARE-Act broker fee, deposit, and no-fee status.",
            }
            if rent is not None:
                stub["rent"] = rent
            beds = _to_float(row.get("bedrooms"))
            if beds is not None:
                stub["bedrooms"] = beds
                stub["unit_type"] = "studio" if beds == 0 else f"{int(beds)}BR"
            sqft = _to_int(row.get("squareFootage"))
            if sqft is not None:
                stub["sqft"] = sqft
            # RentCast returns no origin URL -> a plain, no-network "find it" search
            # link so the user can reach the real page and capture the fee fields.
            if address:
                stub["url"] = "https://www.google.com/search?q=" + urllib.parse.quote(
                    address + " apartment for rent")
            # Decisive NYC fee / deposit / stabilization fields are deliberately LEFT
            # UNSET (None = unknown). They are never fabricated here (I2).
            stubs.append(stub)
        return stubs
