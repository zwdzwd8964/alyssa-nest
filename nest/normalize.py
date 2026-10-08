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
#  G16: apartment identity = street address + unit number + locality          #
# --------------------------------------------------------------------------- #
# ``canonical_address`` stays exactly as it is: the DHCR rent-stab dataset is persisted
# under its keys (enrichment/rentstab.py). Identity needs two more collapses on top of
# it, so they live in their own function instead of changing that one.
_ORDINAL = re.compile(r"^(\d+)(?:st|nd|rd|th)$")
_WORD_ORDINALS = {"first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
                  "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10"}
_UNIT_TAIL = re.compile(r"\b(?:apt|apartment|unit|ste|suite|fl|floor|rm|room)\b.*$")


def identity_address(address):
    """The street address as an identity key: ``canonical_address`` plus two collapses
    it lacks — a unit written as words ('Apt 4B', 'Unit 2') is cut like '#4B', and an
    ordinal loses its suffix ('64th' -> '64', 'Fifth' -> '5'), so "248 West 64th Street"
    and "248 W 64 St" key the same. House numbers never carry ordinals, so this is safe;
    a hyphenated Queens house number ('75-25') stays two tokens. None on empty input."""
    canon = canonical_address(address)
    if not canon:
        return None
    canon = _UNIT_TAIL.sub("", canon).strip()
    toks = []
    for t in canon.split():
        m = _ORDINAL.match(t)
        toks.append(m.group(1) if m else _WORD_ORDINALS.get(t, t))
    out = " ".join(toks).strip()
    return out or None


# The localities identity separates. The same street line repeats across them —
# Broadway runs through Manhattan, Brooklyn, Bayonne and West New York — so an address
# alone is not an apartment. New York City resolves to its borough, New Jersey to its
# municipality. Names are matched against StreetEasy's building-slug suffix
# ('...-north_bergen' -> 'north bergen') and its neighborhood strings. A name that is
# missing here resolves to '' (unknown), which never merges anything by itself; extend
# the sets when the corpus reaches a new area.
_BOROUGH_NEIGHBORHOODS = {
    "manhattan": {
        "manhattan", "new york", "new york city", "nyc", "east harlem", "central harlem", "harlem",
        "west harlem", "upper west side", "upper east side", "lincoln square", "yorkville",
        "lenox hill", "carnegie hill", "inwood", "washington heights", "hudson heights",
        "fort george", "hamilton heights", "morningside heights", "manhattan valley",
        "sutton place", "roosevelt island", "gramercy", "gramercy park", "east village",
        "west village", "greenwich village", "lower east side", "chinatown", "little italy",
        "nolita", "soho", "tribeca", "financial district", "battery park city", "chelsea",
        "flatiron", "nomad", "midtown", "midtown east", "midtown west", "hell's kitchen",
        "clinton", "kips bay", "murray hill", "turtle bay", "stuyvesant town", "two bridges",
        "marble hill",
    },
    "brooklyn": {
        "brooklyn", "east flatbush", "flatbush", "midwood", "gravesend", "bay ridge",
        "sunset park", "brownsville", "bath beach", "bensonhurst", "sheepshead bay",
        "kensington", "brighton beach", "borough park", "weeksville", "prospect lefferts gardens",
        "homecrest", "fort hamilton", "ditmas park", "crown heights", "prospect park south",
        "park slope", "manhattan beach", "greenpoint", "farragut", "east new york", "coney island",
        "bushwick", "bergen beach", "madison", "mapleton", "williamsburg", "east williamsburg",
        "bedford-stuyvesant", "bed-stuy", "stuyvesant heights", "fort greene", "clinton hill",
        "prospect heights", "boerum hill", "carroll gardens", "cobble hill", "red hook",
        "gowanus", "dumbo", "brooklyn heights", "downtown brooklyn", "windsor terrace",
        "dyker heights", "marine park", "mill basin", "canarsie", "cypress hills", "ocean hill",
        "flatlands", "ocean parkway", "wingate", "rugby", "gerritsen beach", "sea gate",
    },
    "queens": {
        "queens", "astoria", "ditmars-steinway", "steinway", "sunnyside", "kew gardens",
        "kew gardens hills", "jamaica", "jamaica hills", "jamaica estates", "south jamaica",
        "jackson heights", "ozone park", "south ozone park", "maspeth", "woodside",
        "queens village", "corona", "north corona", "flushing", "elmhurst", "east elmhurst",
        "briarwood", "middle village", "glendale", "fresh meadows", "forest hills", "rego park",
        "woodhaven", "lindenwood", "the rockaways", "rockaway park", "far rockaway", "bayswater",
        "arverne", "belle harbor", "ridgewood", "long island city", "lic", "hunters point",
        "richmond hill", "howard beach", "bayside", "whitestone", "college point", "auburndale",
        "hollis", "st. albans", "saint albans", "springfield gardens", "laurelton", "rosedale",
        "cambria heights", "little neck", "douglaston", "oakland gardens", "bellerose",
        "glen oaks", "pomonok", "hillcrest", "utopia", "holliswood",
    },
    "bronx": {
        "bronx", "the bronx", "university heights", "fordham", "williamsbridge", "tremont",
        "east tremont", "norwood", "mott haven", "morris heights", "fieldston", "concourse",
        "bedford park", "wakefield", "riverdale", "north riverdale", "pelham parkway",
        "parkchester", "mt. hope", "mount hope", "morrisania", "morris park", "melrose",
        "longwood", "kingsbridge", "kingsbridge heights", "highbridge", "crotona park east",
        "bronxwood", "soundview", "castle hill", "throgs neck", "country club", "city island",
        "co-op city", "eastchester", "edenwald", "baychester", "allerton", "van nest",
        "hunts point", "port morris", "belmont", "west farms", "claremont", "spuyten duyvil",
        "pelham bay", "schuylerville", "clason point", "unionport",
    },
    "staten island": {
        "staten island", "west brighton", "south beach", "saint george", "st. george",
        "new springville", "tompkinsville", "stapleton", "new dorp", "great kills",
        "tottenville", "port richmond", "mariners harbor", "annadale", "eltingville",
        "grasmere", "rosebank", "arrochar", "new brighton", "westerleigh", "dongan hills",
        "midland beach", "huguenot", "graniteville", "elm park",
    },
}
_NJ_MUNICIPALITIES = {
    "jersey city", "west new york", "north bergen", "union city", "bayonne", "guttenberg",
    "fort lee", "cliffside park", "weehawken", "hoboken", "kearny", "secaucus", "edgewater",
    "harrison", "newark", "east newark",
}
# Jersey City neighborhoods StreetEasy shows on its own (without the city name).
_JERSEY_CITY_NEIGHBORHOODS = {
    "the heights", "mcginley square", "journal square", "bergen/lafayette", "bergen-lafayette",
    "west side", "historic downtown", "downtown jersey city", "greenville", "paulus hook",
    "hamilton park", "van vorst park", "the waterfront", "newport", "west bergen",
    "liberty harbor",
}
_LOCALITY_OF: dict = {}
for _borough, _names in _BOROUGH_NEIGHBORHOODS.items():
    for _name in _names:
        _LOCALITY_OF[_name] = _borough
for _name in _NJ_MUNICIPALITIES:
    _LOCALITY_OF[_name] = _name
for _name in _JERSEY_CITY_NEIGHBORHOODS:
    _LOCALITY_OF[_name] = "jersey city"


def _locality_name(text):
    """One neighborhood / city string -> its locality, or '' when unknown."""
    s = re.sub(r"\s+", " ", str(text or "").replace("_", " ")).strip().lower()
    if not s:
        return ""
    if s in _LOCALITY_OF:
        return _LOCALITY_OF[s]
    # "Park Slope, Brooklyn" / "Gramercy, Manhattan": the part after the comma names it.
    for part in reversed([p.strip() for p in s.split(",") if p.strip()]):
        if part in _LOCALITY_OF:
            return _LOCALITY_OF[part]
    return ""


def locality(url=None, neighborhood=None):
    """The locality of a listing for identity: StreetEasy's building-slug suffix first
    ('/building/1208-50-street-north_bergen/1' -> 'north bergen'), else its neighborhood
    ('McGinley Square' -> 'jersey city', 'East Harlem' -> 'manhattan'), else '' (unknown).
    Never guessed: only an ADDRESS slug (it starts with a house number) names a place by its
    last word; a building-name slug ('the-solis', 'one-madison', 'the-harrison') never does."""
    if url:
        m = re.search(r"/building/([^/?#]+)", str(url))
        if m and re.match(r"\d", m.group(1)):
            found = _locality_name(m.group(1).split("-")[-1])
            if found:
                return found
    return _locality_name(neighborhood)


# G18 (D21): New York City's laws (the FARE Act, the one-month deposit cap, the $20
# application-fee cap, DHCR) are tested against the five boroughs, the localities
# ``locality`` resolves every NYC neighborhood to.
NYC_BOROUGHS = frozenset(_BOROUGH_NEIGHBORHOODS)


def in_five_boroughs(url=None, neighborhood=None):
    """PURE: True when the listing's locality is one of the five boroughs, False when it is
    a known place outside New York City (a New Jersey municipality or Jersey City
    neighborhood), None when the locality is unknown — the caller keeps its old behaviour
    then, never guesses."""
    loc = locality(url, neighborhood)
    if not loc:
        return None
    return loc in NYC_BOROUGHS


def address_key(address, loc):
    """``'<identity address>|<locality>'`` — the building's natural key — or '' when
    either part is unknown (an unkeyed building never merges by key)."""
    ident = identity_address(address)
    loc = (loc or "").strip().lower()
    return f"{ident}|{loc}" if ident and loc else ""


def se_listing_id(url, attributes=None):
    """The StreetEasy listing ID of one advertisement, or None: from a ``/rental/<id>``
    URL (also ``/building/<slug>/rental/<id>``), else the ``listing_id`` a detail page
    carried (``attributes['listing_id']``). Two rows with the same ID are the same ad."""
    m = re.search(r"/rental/(\d+)", str(url or ""))
    if m:
        return m.group(1)
    val = (attributes or {}).get("listing_id")
    if val is not None and not isinstance(val, bool):
        s = str(val).strip()
        if re.fullmatch(r"\d+", s):
            return s
    return None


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
