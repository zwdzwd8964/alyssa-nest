"""G9 StreetEasy DETAIL-page extraction primitives (RSC flight chunks + ld+json).

The current ``se_parser`` reads only ``__NEXT_DATA__`` + ld+json, which recovers
almost nothing from modern StreetEasy pages: they carry their data in Next.js RSC
flight chunks (``self.__next_f.push([1,"…escaped json…"])``) plus an ld+json
``@graph``. This module is the shared, source-of-truth set of PRIMITIVES that the
G9 tournament winner composes:

  * ``rsc_blob(soup)``   — concatenate + JSON-unescape every RSC push chunk.
  * ``ldjson_nodes(soup)`` — every ld+json object (the flattened ``@graph``).
  * ``extract_balanced(blob, key)`` — pull the balanced JSON object/array that a
    given anchor key introduces out of the RSC stream (string/escape aware), and
    ``json.loads`` it — so ``pricing`` / ``propertyHistory`` / ``media`` come back
    as real typed dicts, not regex guesses.

Honesty (I2): these primitives only LOCATE and decode payload that is actually
present; a key that is absent yields None. They never fabricate. English-only (I8).
"""
from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup


def _soup(html):
    try:
        return BeautifulSoup(html or "", "lxml")
    except Exception:
        return BeautifulSoup(html or "", "html.parser")


# --------------------------------------------------------------------------- #
#  RSC flight chunks                                                           #
# --------------------------------------------------------------------------- #
_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[\d+\s*,\s*(".*?")\]\)', re.DOTALL)


def rsc_blob(soup_or_html):
    """Concatenate every ``self.__next_f.push`` string argument (JSON-unescaped)
    into one blob. The listing data appears as JSON substrings inside it. Returns
    '' when the page carries no RSC chunks (an older page shape)."""
    soup = soup_or_html if isinstance(soup_or_html, BeautifulSoup) else _soup(soup_or_html)
    parts = []
    for s in soup.find_all("script"):
        t = s.string or s.get_text() or ""
        if "self.__next_f.push" not in t:
            continue
        for m in _PUSH_RE.finditer(t):
            try:
                parts.append(json.loads(m.group(1)))   # JSON-unescape the quoted arg
            except Exception:
                continue
    return "".join(parts)


# --------------------------------------------------------------------------- #
#  ld+json @graph                                                              #
# --------------------------------------------------------------------------- #
def ldjson_nodes(soup_or_html):
    """Every ld+json object on the page, with any ``@graph`` flattened into the
    top level. Malformed blocks are skipped (never raise)."""
    soup = soup_or_html if isinstance(soup_or_html, BeautifulSoup) else _soup(soup_or_html)
    nodes = []
    for s in soup.select('script[type="application/ld+json"]'):
        try:
            blob = json.loads(s.get_text())
        except Exception:
            continue
        if isinstance(blob, dict) and isinstance(blob.get("@graph"), list):
            nodes.extend(n for n in blob["@graph"] if isinstance(n, dict))
        elif isinstance(blob, dict):
            nodes.append(blob)
        elif isinstance(blob, list):
            nodes.extend(n for n in blob if isinstance(n, dict))
    return nodes


def ldjson_by_type(nodes, type_name):
    """All @graph nodes whose ``@type`` matches (case-insensitive)."""
    tn = type_name.lower()
    return [n for n in nodes if str(n.get("@type", "")).lower() == tn]


# --------------------------------------------------------------------------- #
#  Balanced-structure extraction out of the RSC stream                         #
# --------------------------------------------------------------------------- #
def _match_balanced(blob, open_idx):
    """Return the substring of a balanced {...} or [...] starting at ``open_idx``,
    respecting JSON string literals + escapes, or None if it never closes."""
    open_ch = blob[open_idx]
    close_ch = {"{": "}", "[": "]"}.get(open_ch)
    if close_ch is None:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(open_idx, len(blob)):
        c = blob[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return blob[open_idx:i + 1]
    return None


def extract_balanced(blob, key):
    """Find ``"key":`` in the RSC blob and decode the balanced object/array that
    follows into a real Python value. Returns None if the key is absent or the
    structure does not cleanly decode. Tries each occurrence (the first that
    decodes wins), so a decoy earlier mention does not block a real one later."""
    if not blob:
        return None
    needle = '"' + key + '":'
    start = 0
    while True:
        i = blob.find(needle, start)
        if i < 0:
            return None
        j = i + len(needle)
        # skip whitespace to the value's first char
        while j < len(blob) and blob[j] in " \t\r\n":
            j += 1
        if j < len(blob) and blob[j] in "{[":
            frag = _match_balanced(blob, j)
            if frag:
                try:
                    return json.loads(frag)
                except Exception:
                    pass
        start = i + len(needle)


def scalar_after(blob, key):
    """The scalar value immediately after ``"key":`` in the RSC blob (string,
    number, bool, or null), grounded — returns None if absent/unparseable. Used
    for top-level scalars like daysOnMarket / onMarketAt / listingId / yearBuilt."""
    if not blob:
        return None
    m = re.search(re.escape('"' + key + '":') + r'\s*("(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?|true|false|null)', blob)
    if not m:
        return None
    tok = m.group(1)
    try:
        return json.loads(tok)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
#  Strategy-agnostic field extractors (composed by the tournament winner)      #
#  Every one is GROUNDED: it reads a value that is actually present, or None.  #
# --------------------------------------------------------------------------- #
# is_no_fee honesty policy (G9 tournament): default OFF — do not assert a positive
# no-fee from a broker-less move-in schedule (absence is not proof, I2). The director
# may flip this to True to adopt the stronger "complete schedule minus broker => no
# fee" reading. A broker-fee LINE always sets False regardless (that is grounded).
INFER_NO_FEE_FROM_SCHEDULE = False

_PHOTO_CDN = "https://photos.zillowstatic.com/fp/{key}-se_large_800_400.webp"


def photo_url(key):
    """Build the CDN URL for a StreetEasy photo key (URL only — the download is a
    deferred G9.x leaf). None for a falsy key."""
    return _PHOTO_CDN.format(key=key) if key else None


def _fee_amount(fee):
    """The flat dollar amount of a moveInFees / additionalFees entry, when it is a
    grounded FLAT_FEE quantifier — else None (percentage/again-unknown stays None)."""
    calc = (fee or {}).get("calculation") or {}
    if calc.get("calculationType") == "FLAT_FEE":
        q = calc.get("feeQuantifier")
        if isinstance(q, (int, float)) and not isinstance(q, bool):
            return float(q)
    return None


def parse_pricing(pricing):
    """Grounded financial fields from the RSC ``pricing`` object. Deposit and broker
    fee fall back to the typed ``moveInFees`` breakdown when the scalar is null
    (the real pages leave ``securityDeposit`` null but list it under moveInFees).
    ``is_no_fee`` is DERIVED honestly: an explicit broker-fee line -> False; NO
    broker-fee line is NOT proof of no-fee -> stays None (never fabricated).

    G15.3: every OTHER required line (a credit check, a move-in fee or deposit, an
    administration fee, ...) is kept in ``other_move_in_fees`` as {label, amount,
    refundable} — ``amount`` is None when it is not a flat dollar figure (a per-applicant
    credit check). Dropping them made a move-in total read as complete while charges
    StreetEasy lists were never counted (I2). None when there are no such lines."""
    out = {"rent": None, "security_deposit": None, "net_effective_rent": None,
           "months_free": None, "application_fee": None, "tenant_broker_fee": None,
           "is_no_fee": None, "lease_length_months": None, "other_move_in_fees": None}
    if not isinstance(pricing, dict):
        return out
    price = pricing.get("price")
    if isinstance(price, (int, float)) and not isinstance(price, bool):
        out["rent"] = float(price)
    for k, dst in (("securityDeposit", "security_deposit"),
                   ("netEffectiveRent", "net_effective_rent"),
                   ("monthsFree", "months_free"),
                   ("leaseTermMonths", "lease_length_months")):
        v = pricing.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[dst] = float(v) if dst != "lease_length_months" else int(v)

    fees = pricing.get("moveInFees") or []
    saw_broker = False
    other = []
    for fee in fees:
        label = str((fee or {}).get("typeLabel", "")).lower()
        amt = _fee_amount(fee)
        if "broker" in label:
            saw_broker = True
            if amt is not None:
                out["tenant_broker_fee"] = amt
        elif "application" in label:
            if out["application_fee"] is None and amt is not None:
                out["application_fee"] = amt
        elif "security" in label:
            if out["security_deposit"] is None and amt is not None:
                out["security_deposit"] = amt
        elif isinstance(fee, dict) and str(fee.get("requirement") or "").upper() == "REQUIRED":
            other.append({
                "label": str(fee.get("typeLabel") or "").strip() or "fee",
                "amount": amt,
                "refundable": ((fee.get("refundability") or {}).get("type") == "REFUNDABLE"),
            })
    if other:
        out["other_move_in_fees"] = other
    # is_no_fee, derived HONESTLY from the move-in fee schedule. An explicit broker-fee
    # line -> False (grounded, decisive). The G9 parser tournament's honesty finding:
    # a positive no-fee is UNTESTABLE from the RSC alone (0/67 corpus pages carry a
    # structured no-fee key, and absence of a broker-fee line is NOT proof) — so by
    # default we DO NOT assert True from a broker-less schedule; it stays None (I2, the
    # binding G9 constraint, and doc §0). The captured description prose ("No brokers
    # fee") is the grounded signal the G8 brain reads instead. Set INFER_NO_FEE below to
    # opt into the stronger "complete-schedule-minus-broker => True" reading.
    if saw_broker:
        out["is_no_fee"] = False
    elif fees and INFER_NO_FEE_FROM_SCHEDULE:
        out["is_no_fee"] = True
    return out


def parse_property_history(property_history):
    """Flatten RSC ``propertyHistory`` into grounded event rows
    ``{event_date, event_type, price, source_listing_ref}``. Empty list when absent."""
    rows = []
    for entry in property_history or []:
        ref = str((entry or {}).get("listingId", "") or "")
        for ev in (entry or {}).get("rentalEventsOfInterest", []) or []:
            price = ev.get("price")
            rows.append({
                "event_date": ev.get("date"),
                "event_type": str(ev.get("status", "") or "").lower() or "event",
                "price": float(price) if isinstance(price, (int, float)) and not isinstance(price, bool) else None,
                "source_listing_ref": ref,
            })
    return rows


_MILES_RE = re.compile(r"([\d.]+)\s*mile")


def parse_transit(subway_nodes):
    """ld+json ``SubwayStation`` nodes -> grounded transit rows
    ``{station, lines, distance_text, distance_feet}``. Distance in feet is derived
    from the 'X miles' string (5280 ft/mi); left None when unparseable."""
    rows = []
    for st in subway_nodes or []:
        props = {str(p.get("name", "")).lower(): p.get("value")
                 for p in st.get("additionalProperty", []) or [] if isinstance(p, dict)}
        dtext = str(props.get("distance", "") or "")
        m = _MILES_RE.search(dtext)
        feet = int(round(float(m.group(1)) * 5280)) if m else None
        rows.append({
            "station": st.get("name") or "",
            "lines": str(props.get("routes", "") or ""),
            "distance_text": dtext,
            "distance_feet": feet,
        })
    return rows


def parse_media(media, property_history):
    """Photo URLs from the current gallery (RSC ``media.photos[].key``) + past-listing
    photos (``propertyHistory[].photos[].key``) -> grounded
    ``{source_url, variant, position}`` rows, de-duplicated by URL (URLs only)."""
    rows, seen = [], set()

    def _add(keys, variant):
        for pos, ph in enumerate(keys or []):
            key = ph.get("key") if isinstance(ph, dict) else ph
            url = photo_url(key)
            if url and url not in seen:
                seen.add(url)
                rows.append({"source_url": url, "variant": variant, "position": pos})

    if isinstance(media, dict):
        _add(media.get("photos"), "gallery")
    for entry in property_history or []:
        _add((entry or {}).get("photos"), "past")
    return rows


def description(nodes, blob):
    """The full 'About' prose — the brain fuel. ld+json ``about.description`` is on
    68/68 corpus detail pages; falls back to the RSC ``description.content`` object.
    Returns None (never '') when genuinely absent."""
    for n in nodes or []:
        ab = n.get("about")
        if isinstance(ab, dict) and isinstance(ab.get("description"), str) and len(ab["description"].strip()) > 20:
            return ab["description"].strip()
    for n in nodes or []:
        if str(n.get("@type", "")) in ("Apartment", "RealEstateListing", "Product"):
            desc = n.get("description")
            if isinstance(desc, str) and len(desc.strip()) > 40:
                return desc.strip()
    dob = extract_balanced(blob, "description")
    if isinstance(dob, dict) and isinstance(dob.get("content"), str) and len(dob["content"].strip()) > 20:
        return dob["content"].strip()
    return None


def unit_amenities(blob, nodes):
    """De-duplicated unit + building amenity labels, grounded in ld+json
    ``amenityFeature`` (typed name+value) plus the RSC ``amenities.list`` /
    ``features.list``. Lower-snake tokens as StreetEasy emits them. None when empty."""
    out, seen = [], set()

    def _add(label):
        s = str(label).strip().lower()
        if s and s not in seen:
            seen.add(s)
            out.append(s)

    for n in nodes or []:
        if str(n.get("@type", "")) in ("Apartment", "ApartmentComplex"):
            for a in n.get("amenityFeature", []) or []:
                if isinstance(a, dict) and a.get("value") and a.get("name"):
                    _add(a["name"])
    for key in ("amenities", "features"):
        obj = extract_balanced(blob, key)
        if isinstance(obj, dict):
            for v in obj.get("list", []) or []:
                _add(v)
    return out or None


def _valid_latlng(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    return (lat, lng) if -90 <= lat <= 90 and -180 <= lng <= 180 else None


def geo(nodes, blob=None):
    """(lat, lng) grounded in the page. Primary: ld+json ApartmentComplex/Apartment
    geo node. Fallback (grafted from RSC-Prime): the RSC ``geoCenter`` object, so geo
    survives a page whose ld+json omits it. (None, None) when neither is present."""
    for n in nodes or []:
        g = n.get("geo")
        if isinstance(g, dict):
            ok = _valid_latlng(g.get("latitude"), g.get("longitude"))
            if ok:
                return ok
    if blob:
        gc = extract_balanced(blob, "geoCenter")
        if isinstance(gc, dict):
            ok = _valid_latlng(gc.get("latitude"), gc.get("longitude"))
            if ok:
                return ok
    return (None, None)


# --------------------------------------------------------------------------- #
#  Top-level detail parse — cross-validating strategy (the tournament winner)  #
# --------------------------------------------------------------------------- #
def _apartment_address(nodes):
    for n in nodes or []:
        if str(n.get("@type", "")) == "Apartment":
            addr = n.get("address")
            if isinstance(addr, dict) and addr.get("streetAddress"):
                return addr["streetAddress"].strip(), (addr.get("addressLocality") or "").strip()
    return None, None


def _ldjson_monthly_rent(nodes):
    """The ld+json Apartment 'Monthly Rent' value ('$1,799/mo') as an int, for cross-check."""
    for n in nodes or []:
        if str(n.get("@type", "")) == "Apartment":
            for p in n.get("additionalProperty", []) or []:
                if isinstance(p, dict) and str(p.get("name", "")).lower() == "monthly rent":
                    m = re.search(r"[\d,]+", str(p.get("value", "")))
                    if m:
                        return int(m.group().replace(",", ""))
    return None


def _int_or_none(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if lo <= v <= hi else None


def parse_detail(html, url):
    """Parse a StreetEasy DETAIL page into a Nest-shaped listing dict + block sidecar.

    CROSS-VALIDATING (the G9 tournament strategy): RSC flight chunks are primary for
    financials / counts / property-history; the ld+json ``@graph`` is primary for
    address / geo / amenities / transit / description; where the two disagree on a
    shared field (e.g. rent), the higher-confidence structured source wins AND the
    conflict is recorded in ``_blocks['conflicts']`` rather than silently resolved.

    Honesty (I2): every emitted value is grounded in the payload or left None; a
    field that cannot be confidently located is omitted, never guessed. Never raises
    — a page it cannot read returns a minimal dict with ``_parse_status='raw_only'``.
    """
    try:
        soup = _soup(html)
        blob = rsc_blob(soup)
        nodes = ldjson_nodes(soup)
        clean_url = (url or "").split("?")[0] or None

        street, locality = _apartment_address(nodes)
        pricing = parse_pricing(extract_balanced(blob, "pricing"))
        conflicts = []

        # rent: RSC pricing.price is authoritative; cross-check the ld+json string.
        rent = pricing["rent"]
        ld_rent = _ldjson_monthly_rent(nodes)
        if rent is not None and ld_rent is not None and abs(rent - ld_rent) > 1:
            conflicts.append({"field": "rent", "rsc": rent, "ldjson": ld_rent, "kept": "rsc"})
        elif rent is None and ld_rent is not None:
            rent = float(ld_rent)

        beds = scalar_after(blob, "bedroomCount")
        full_ba = scalar_after(blob, "fullBathroomCount")
        half_ba = scalar_after(blob, "halfBathroomCount")
        baths = None
        if isinstance(full_ba, (int, float)) and not isinstance(full_ba, bool):
            baths = float(full_ba) + (0.5 if (isinstance(half_ba, (int, float)) and half_ba) else 0.0)
        sqft = _int_or_none(scalar_after(blob, "livingAreaSize"), 50, 50000)
        lat, lng = geo(nodes, blob)

        beds_i = _int_or_none(beds, 0, 20)
        listing = {
            "url": clean_url,
            "address": street,
            "unit": normalize_unit(clean_url, street),
            "neighborhood": (locality or "").title() or None,
            "unit_type": ("studio" if beds_i == 0 else (f"{beds_i}BR" if beds_i else None)),
            "bedrooms": beds_i,
            "baths": baths,
            "sqft": sqft,
            "rent": rent,
            "is_no_fee": pricing["is_no_fee"],
            "tenant_broker_fee": pricing["tenant_broker_fee"],
            "security_deposit": pricing["security_deposit"],
            "net_effective_rent": pricing["net_effective_rent"],
            "application_fee": pricing["application_fee"],
            "other_move_in_fees": pricing["other_move_in_fees"],
            "months_free": pricing["months_free"],
            "lease_length_months": pricing["lease_length_months"],
            "description": description(nodes, blob),
            "amenities": unit_amenities(blob, nodes),
            "lat": lat, "lng": lng,
            "year_built": _int_or_none(scalar_after(blob, "yearBuilt"), 1800, 2100),
            "days_on_market": _int_or_none(scalar_after(blob, "daysOnMarket"), 0, 100000),
            "on_market_at": scalar_after(blob, "onMarketAt"),
            "listing_id": scalar_after(blob, "listingId"),
            "source": "streeteasy",
            "capture_kind": "detail",
        }
        subway = ldjson_by_type(nodes, "SubwayStation")
        blocks = {
            "property_history": parse_property_history(extract_balanced(blob, "propertyHistory")),
            "transit": parse_transit(subway),
            "media": parse_media(extract_balanced(blob, "media"), extract_balanced(blob, "propertyHistory")),
            "conflicts": conflicts,
        }
        # A detail page we recognized at all has a pricing object or an Apartment node.
        status = "parsed" if (pricing["rent"] is not None or street or blocks["property_history"]) else "raw_only"
        listing["_parse_status"] = status
        listing["_blocks"] = blocks
        return listing
    except Exception:
        return {"url": (url or "").split("?")[0] or None, "source": "streeteasy",
                "capture_kind": "detail", "_parse_status": "raw_only",
                "_blocks": {"property_history": [], "transit": [], "media": [], "conflicts": []}}


def normalize_unit(url, address):
    """Thin re-export of the canonical unit-number extractor (kept in ``normalize``)
    so the parser has a single import surface."""
    from .. import normalize
    return normalize.unit_number(url, address)
