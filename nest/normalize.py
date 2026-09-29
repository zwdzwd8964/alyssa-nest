"""Canonical identity + dedup normalization — the single source of truth (G9).

The data sub-charter (§4) names two failure points, and this module owns BOTH in
ONE place so no two callers can drift:

  * Unit-identity collisions. "1277 E 14th St" and "1277 East 14th Street" must key
    to the SAME building, or a unit gets split across duplicate building rows.
    -> ``building_slug`` (URL-first, the stable key) + ``canonical_address`` (the
    fallback formatter, applied everywhere before the (building, unit) key is built).

  * Snapshot hash instability. Raw payloads carry volatile noise (timestamps, view
    counters, ad/tracking slots); hashing them raw means ``content_hash`` never
    matches and dedup never fires. -> ``content_hash`` hashes a NORMALIZED projection
    with the volatile keys stripped, and the strip list lives here, in one place.

Honesty (I2): this module only reshapes strings for KEYING and strips noise for
hashing; it never invents or promotes a field. English-only (I8).
"""
from __future__ import annotations

import hashlib
import json
import re

# --------------------------------------------------------------------------- #
#  Building slug + unit number (URL-first identity)                            #
# --------------------------------------------------------------------------- #
def building_slug(url, address=None):
    """Normalized building key from a StreetEasy URL (preferred) or address.

    https://streeteasy.com/building/180-riverside-blvd/15e -> '180-riverside-blvd'
    https://streeteasy.com/rental/5084524                  -> 'rental-5084524'
    Falls back to a slugified canonical address (unit stripped) when no building URL.
    Mirrors the proven ``data_test/capture_db._building_slug`` and extends it to the
    /rental/<id> shape that also appears in the archive.
    """
    if url:
        m = re.search(r"/building/([^/?#]+)", url)
        if m:
            return m.group(1).lower()
        m = re.search(r"/rental/(\d+)", url)
        if m:
            return "rental-" + m.group(1)
    canon = canonical_address(address)
    if canon:
        return re.sub(r"[^a-z0-9]+", "-", canon).strip("-") or None
    return None


# G15.3: StreetEasy ROUTE keywords that can follow a building slug but are never a
# unit. ``/building/<slug>/rental/<listing-id>`` is a real URL shape (a building-level
# listing with no unit in the path); reading its "rental" segment as the unit minted
# one fake "rental" unit per building and filed unrelated listings under it. "sale" /
# the plurals are the same route family, kept here so a sale URL can never do it too.
ROUTE_SEGMENTS = frozenset({"rental", "rentals", "sale", "sales"})


def unit_number(url, address=None):
    """The unit segment: /building/<slug>/<unit> -> '<unit>', else the '#4D' suffix
    of an address. Lower-cased and trimmed. None when no unit is expressed (a
    whole-building or bare-rental listing) — an honest unknown, never fabricated.

    G15.3: a route keyword in the unit position (``/building/<slug>/rental/<id>``)
    is NOT a unit — it falls through to the address suffix, else None."""
    if url:
        m = re.search(r"/building/[^/?#]+/([^/?#]+)", url)
        if m:
            seg = m.group(1).split("?")[0].strip().lower()
            if seg and seg not in ROUTE_SEGMENTS:
                return seg
    if address:
        m = re.search(r"#\s*([A-Za-z0-9\-]+)", str(address))
        if m:
            return m.group(1).strip().lower() or None
    return None


# Whole-token expansions so two spellings of one street collapse to one key.
# Directionals + the common NYC street-type suffixes. Applied token-wise only
# (never as substrings), after the unit suffix is stripped.
_ADDR_TOKENS = {
    "e": "east", "w": "west", "n": "north", "s": "south",
    "st": "street", "str": "street", "ave": "avenue", "av": "avenue",
    "blvd": "boulevard", "pkwy": "parkway", "pky": "parkway",
    "rd": "road", "dr": "drive", "ln": "lane", "ct": "court",
    "pl": "place", "sq": "square", "ter": "terrace", "hwy": "highway",
    "plz": "plaza", "cir": "circle",
}


def canonical_address(address):
    """One canonical street-address string for keying (NOT for display).

    Lower-cases, drops the unit suffix ('#4D'), expands directional + street-type
    abbreviations on whole tokens, and collapses punctuation/whitespace, so
    "1277 E 14th St" and "1277 East 14th Street #708A" both become
    "1277 east 14th street". Returns None on empty input.
    """
    if not address:
        return None
    a = re.sub(r"#.*$", "", str(address))          # drop the unit suffix
    a = a.split(",")[0]                             # keep the street line only
    a = a.lower()
    a = re.sub(r"[^a-z0-9\s]", " ", a)              # punctuation -> space
    toks = [t for t in a.split() if t]
    toks = [_ADDR_TOKENS.get(t, t) for t in toks]
    out = " ".join(toks).strip()
    return out or None


# --------------------------------------------------------------------------- #
#  Snapshot content hash (dedup over a normalized projection)                  #
# --------------------------------------------------------------------------- #
# Keys stripped before hashing so volatile page noise never defeats dedup. Kept
# HERE, in one place (the sub-charter's maintained strip list). Matched
# case-insensitively against the token-normalized key name.
VOLATILE_KEYS = frozenset({
    "capturedat", "capturedon", "scrapedat", "fetchedat", "generatedat",
    "timestamp", "ts", "now", "servertime", "requestid", "requesttime",
    "viewcount", "views", "pageviews", "impressions", "impressioncount",
    "sessionid", "session", "csrf", "csrftoken", "nonce", "traceid",
    "adslot", "ads", "gtm", "ga", "gclid", "utm", "utmsource", "utmmedium",
    "utmcampaign", "utmcontent", "utmterm", "clientid", "visitorid",
    "lastseenat", "lastcapturedat", "updatedat", "cachekey", "etag",
})


def _norm_key(k):
    return re.sub(r"[_\-\s]+", "", str(k)).lower()


def _strip_volatile(obj):
    """Recursively drop volatile keys so the hash reflects only stable content."""
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items()
                if _norm_key(k) not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_strip_volatile(v) for v in obj]
    return obj


def content_hash(payload):
    """Stable SHA-256 over the normalized projection of a capture payload.

    Strips the volatile keys, then hashes canonical JSON (sorted keys, compact).
    Identical stable content -> identical hash (dedup fires; ``last_seen_at`` bumps).
    A changed price/description -> a different hash -> a new snapshot (versioned for
    free). Accepts a dict/list payload or a raw string (hashed directly)."""
    if isinstance(payload, str):
        blob = payload
    else:
        projection = _strip_volatile(payload)
        blob = json.dumps(projection, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
