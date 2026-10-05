"""
Nest shared StreetEasy parser + renderer.

This module is the single place where captured StreetEasy HTML (grabbed from the
user's OWN browser by the extension / bookmarklet / Save-As fallback) is turned
into Nest-shaped listing dicts, and where the warm card-grid HTML is rendered.

We NEVER fetch StreetEasy from code (PerimeterX blocks automated access). A human
loads the page in their real browser; we only parse the rendered DOM they send us.

Public API
----------
    parse_page(html, url, kind="auto") -> list[dict]
        SEARCH page  (has [data-testid="listing-card"] cards) -> many listings,
                      lat/lng attached from the page's ld+json @graph by url match.
        DETAIL page  (has <script id="__NEXT_DATA__"> or a detail ld+json) -> ONE
                      listing, parsed DEFENSIVELY (recursively hunt plausible keys;
                      fill fee/deposit/no-fee/rent-stabilized/amenities/description
                      when confidently found, else null). Never invent.

    render_html(listings, out_path, meta=None) -> None
        Warm card grid (reuses discover.py's proven CSS), sort control, per-card
        "captured via <kind>" tag, and a compact "true upfront" line when a detail
        capture supplied fees / deposit / broker fee.

Honesty (project rule I2): unknown -> None. We never fabricate a field.
English-only (project rule I8).
"""
import re
import json
import html as _html
from datetime import datetime

from bs4 import BeautifulSoup


# --------------------------------------------------------------------------- #
#  Soup helper (lxml if available, else the stdlib parser)                     #
# --------------------------------------------------------------------------- #
def _soup(html):
    try:
        return BeautifulSoup(html or "", "lxml")
    except Exception:
        return BeautifulSoup(html or "", "html.parser")


def _num(s):
    """First integer found in a string (commas stripped), else None."""
    if s is None:
        return None
    if isinstance(s, (int,)) and not isinstance(s, bool):
        return int(s)
    if isinstance(s, float):
        return int(s)
    m = re.search(r"[\d,]+", str(s))
    return int(m.group().replace(",", "")) if m else None


def _now_iso():
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
#  SEARCH-page parsing (reuses the proven logic from discover.py)             #
# --------------------------------------------------------------------------- #
def _img(card):
    for im in card.select("img"):
        for attr in ("src", "data-src"):
            v = im.get(attr) or ""
            if v.startswith("http") and "data:" not in v:
                return v
        ss = im.get("srcset") or ""
        if ss.strip().startswith("http"):
            return ss.split()[0]
    return None


def _search_geo(soup):
    """Map url (no query, no trailing slash) -> (lat, lng) from ld+json @graph."""
    geo = {}
    for s in soup.select('script[type="application/ld+json"]'):
        try:
            blob = json.loads(s.get_text())
        except Exception:
            continue
        graph = blob.get("@graph") if isinstance(blob, dict) else None
        if not isinstance(graph, list):
            continue
        for it in graph:
            if not isinstance(it, dict):
                continue
            u, g = it.get("url"), it.get("geo")
            if u and isinstance(g, dict) and g.get("latitude") is not None:
                geo[str(u).split("?")[0].rstrip("/")] = (g.get("latitude"), g.get("longitude"))
    return geo


def _parse_search(html, page_url, capture_kind):
    soup = _soup(html)
    geo = _search_geo(soup)
    when = _now_iso()
    rows = []
    for card in soup.select('[data-testid="listing-card"]'):
        # title -> "Apartment in Astoria" (studio titles may lack " in ")
        t_el = card.select_one('[class*="ListingDescription-module__title"]')
        title = t_el.get_text(" ", strip=True) if t_el else None
        ptype, hood = None, None
        if title and " in " in title:
            ptype, hood = [x.strip() for x in title.split(" in ", 1)]
        elif title:
            ptype = title.strip() or None

        # address link (text = address, href = building/unit URL, strip query)
        a = card.select_one('[class*="addressTextAction"]')
        url = None
        if a and a.has_attr("href"):
            url = str(a["href"]).split("?")[0]
        if not url:
            continue  # a card without a url is useless as a candidate

        # price
        price_el = card.select_one('[class*="PriceInfo-module__priceRow"]')
        price = _num(price_el.get_text(" ", strip=True)) if price_el else None

        # price tags -> "base rent" / "no fee"
        tagbox = card.select_one('[class*="PriceInfo-module__tagsContainer"]')
        tags = tagbox.get_text(" ", strip=True).lower() if tagbox else ""

        # beds / baths / sqft
        beds = baths = sqft = None
        for li in card.select('[class*="BedsBathsSqft-module__item"]'):
            txt = li.get_text(" ", strip=True).lower()
            if "studio" in txt:
                beds = 0
            elif "bed" in txt:
                beds = _num(txt)
            elif "bath" in txt:
                # G16: a half bath is real ("1.5 baths"); _num would read it as 1.
                mb = re.search(r"\d+(?:\.\d+)?", txt)
                baths = float(mb.group()) if mb else None
            elif "ft" in txt:
                sqft = _num(txt)  # "- ft²" -> None (unknown)

        # broker ("Listing by <name>")
        broker = None
        bs = card.find(string=re.compile("Listing by"))
        if bs and bs.parent:
            broker = bs.parent.get_text(" ", strip=True).replace("Listing by", "").strip() or None

        latlng = geo.get(url.rstrip("/")) if url else None

        # "Featured" badge — must be an exact text match, not just any tag-text
        # node (StreetEasy uses [data-testid="tag-text"] for many unrelated tags
        # like "No Fee" / "Open House", so presence alone over-reports it).
        featured = any((t.get_text(strip=True) or "").lower() == "featured"
                       for t in card.select('[data-testid="tag-text"]'))

        rows.append({
            "url": url,
            "address": a.get_text(" ", strip=True) if a else None,
            "neighborhood": hood,
            "property_type": ptype,
            "rent": price,
            "is_no_fee": ("no fee" in tags) if tags else None,
            "beds": beds,
            "baths": baths,
            "sqft": sqft,
            "listed_by": broker,
            "featured": featured,
            "image": _img(card),
            "lat": latlng[0] if latlng else None,
            "lng": latlng[1] if latlng else None,
            "source": "streeteasy",
            "captured_at": when,
            "capture_kind": capture_kind,
        })
    return rows


# --------------------------------------------------------------------------- #
#  DETAIL-page parsing (DEFENSIVE: shape of __NEXT_DATA__ is unknown)          #
# --------------------------------------------------------------------------- #
def _walk(obj):
    """Yield (key, value) for every dict entry, recursively (dicts + lists)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(obj, list):
        for it in obj:
            yield from _walk(it)


def _norm_key(k):
    """Split a key into lower-case tokens on camelCase / snake_case / kebab-case
    boundaries, e.g. "parentBuildingId" -> (["parent","building","id"], "parentbuildingid").
    Used so pattern matching is TOKEN-AWARE, not naive substring matching (a naive
    substring match on "lat" would wrongly hit "relatedId" or "translate")."""
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(k))
    s = re.sub(r'[_\-\s]+', ' ', s).lower().strip()
    toks = s.split()
    return toks, ''.join(toks)


def _key_matches(key, patterns):
    """A pattern matches only if it equals a whole token of the key, or the whole
    (joined) key — never a bare substring. This is what keeps decoy Next.js keys
    like "relatedId", "belongsToLon", "parentBuildingId", "pageSize", "displayPrice"
    from fabricating lat/lng/rent/sqft values (honesty rule I2)."""
    toks, join = _norm_key(key)
    return any(p in toks or p == join for p in patterns)


def _first_scalar(root, patterns, coerce, reject_bool=True):
    """First value under a key whose lowercased name contains any pattern and
    which coerce() accepts (returns non-None). Scalars only."""
    for k, v in _walk(root):
        if not _key_matches(k, patterns):
            continue
        if isinstance(v, (dict, list)):
            continue
        if reject_bool and isinstance(v, bool):
            continue
        try:
            out = coerce(v)
        except Exception:
            out = None
        if out is not None:
            return out
    return None


def _first_bool(root, patterns):
    """First boolean-ish value under a matching key (True/False/'true'/'yes'/1)."""
    for k, v in _walk(root):
        if not _key_matches(k, patterns):
            continue
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if v in (0, 1):
                return bool(v)
        if isinstance(v, str):
            s = v.strip().lower()
            if s in ("true", "yes", "y", "1"):
                return True
            if s in ("false", "no", "n", "0"):
                return False
    return None


def _first_str(root, patterns, minlen=1):
    for k, v in _walk(root):
        if not _key_matches(k, patterns):
            continue
        if isinstance(v, str) and len(v.strip()) >= minlen:
            return v.strip()
    return None


def _collect_strings(root, patterns, limit=60):
    """Collect a de-duplicated list of strings from lists/dicts under matching keys.
    Used for amenities / features."""
    out, seen = [], set()

    def _flatten(v):
        vals = []
        if isinstance(v, str):
            vals.append(v)
        elif isinstance(v, list):
            for it in v:
                if isinstance(it, str):
                    vals.append(it)
                elif isinstance(it, dict):
                    # common shapes: {"name": "..."} / {"label": "..."} / {"title": "..."}
                    for nk in ("name", "label", "title", "value", "text"):
                        if isinstance(it.get(nk), str):
                            vals.append(it[nk])
                            break
        elif isinstance(v, dict):
            for kk, vv in v.items():
                if isinstance(vv, bool) and vv:
                    vals.append(str(kk))
                elif isinstance(vv, str):
                    vals.append(vv)
        return vals

    for k, v in _walk(root):
        if not _key_matches(k, patterns):
            continue
        for s in _flatten(v):
            s = s.strip()
            key = s.lower()
            if s and key not in seen:
                seen.add(key)
                out.append(s)
        if len(out) >= limit:
            break
    return out[:limit] or None


def _price_coerce(v):
    """Accept plausible monthly-rent-like numbers only (avoid ids / zip codes)."""
    n = _num(v)
    if n is None:
        return None
    # StreetEasy NYC rents are realistically ~ $500 .. $200,000 / mo.
    if 300 <= n <= 500000:
        return n
    return None


def _small_int(v, lo, hi):
    n = _num(v)
    if n is None:
        return None
    return n if lo <= n <= hi else None


def _address_from(obj):
    """Pull a human street address out of a dict or string address node."""
    if isinstance(obj, str):
        return obj.strip() or None
    if isinstance(obj, dict):
        for k in ("streetAddress", "street_address", "fullAddress", "full_address",
                  "displayAddress", "display_address", "line1", "address1", "addressLine1"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def _next_data_blobs(soup):
    blobs = []
    for s in soup.select('script[id="__NEXT_DATA__"]'):
        try:
            blobs.append(json.loads(s.get_text()))
        except Exception:
            continue
    # some apps use __NEXT_DATA__ without a type; the id selector above covers it
    return blobs


def _ldjson_detail_objects(soup):
    """ld+json objects that look like a single listing (not a search @graph list)."""
    objs = []
    for s in soup.select('script[type="application/ld+json"]'):
        try:
            blob = json.loads(s.get_text())
        except Exception:
            continue
        candidates = []
        if isinstance(blob, dict):
            if isinstance(blob.get("@graph"), list):
                candidates.extend([x for x in blob["@graph"] if isinstance(x, dict)])
            else:
                candidates.append(blob)
        elif isinstance(blob, list):
            candidates.extend([x for x in blob if isinstance(x, dict)])
        for c in candidates:
            t = str(c.get("@type", "")).lower()
            if any(w in t for w in ("apartment", "residence", "product", "house",
                                    "offer", "place", "rental")) or c.get("offers"):
                objs.append(c)
    return objs


def _parse_detail(html, page_url, capture_kind):
    soup = _soup(html)
    roots = _next_data_blobs(soup) + _ldjson_detail_objects(soup)

    def find_scalar(patterns, coerce):
        for r in roots:
            v = _first_scalar(r, patterns, coerce)
            if v is not None:
                return v
        return None

    def find_bool(patterns):
        for r in roots:
            v = _first_bool(r, patterns)
            if v is not None:
                return v
        return None

    def find_str(patterns, minlen=1):
        for r in roots:
            v = _first_str(r, patterns, minlen)
            if v is not None:
                return v
        return None

    def find_list(patterns):
        for r in roots:
            v = _collect_strings(r, patterns)
            if v:
                return v
        return None

    def find_address():
        for r in roots:
            for k, v in _walk(r):
                if _key_matches(k, ("address",)):
                    a = _address_from(v)
                    if a:
                        return a
        return None

    when = _now_iso()
    url = (page_url or "").split("?")[0] or None

    listing = {
        "url": url,
        "address": find_address(),
        "neighborhood": find_str(("neighborhood", "areaname", "area_name", "submarket")),
        "property_type": find_str(("propertytype", "property_type", "unittype",
                                   "unit_type", "residencetype")),
        "rent": find_scalar(("grossrent", "monthlyrent", "askingprice", "askingrent",
                             "listprice", "price", "rent"), _price_coerce),
        "is_no_fee": find_bool(("nofee", "no_fee", "isnofee")),
        "beds": find_scalar(("bedroomcount", "numberofbedrooms", "bedrooms", "beds"),
                            lambda v: _small_int(v, 0, 20)),
        "baths": find_scalar(("bathroomcount", "numberofbathrooms", "bathrooms", "baths"),
                            lambda v: _small_int(v, 0, 20)),
        "sqft": find_scalar(("squarefeet", "sqft", "livingarea", "floorsize"),
                            lambda v: _small_int(v, 50, 50000)),
        "listed_by": find_str(("listedby", "listed_by", "brokername", "broker_name",
                               "agentname", "companyname", "brokeragename")),
        "featured": None,
        "image": find_str(("imageurl", "image", "photo", "contenturl"), minlen=8)
                 if str(find_str(("imageurl", "image", "photo", "contenturl"), minlen=8) or "").startswith("http")
                 else None,
        "lat": find_scalar(("latitude", "lat"), lambda v: float(v) if -90 <= float(v) <= 90 else None),
        "lng": find_scalar(("longitude", "lng"),
                          lambda v: float(v) if -180 <= float(v) <= 180 else None),
        "source": "streeteasy",
        "captured_at": when,
        "capture_kind": capture_kind,
    }

    # ---- detail-only fields: include only when confidently present ----
    detail_only = {
        "tenant_broker_fee": find_scalar(("tenantbrokerfee", "brokerfee", "broker_fee",
                                          "tenantfee", "brokersfee"), _price_coerce),
        "deposit": find_scalar(("securitydeposit", "deposit"), _price_coerce),
        "net_effective_rent": find_scalar(("neteffectiverent", "neteffective",
                                          "effectiverent"), _price_coerce),
        "is_rent_stabilized": find_bool(("rentstabilized", "isrentstabilized",
                                        "rent_stabilized", "stabilized")),
        "utilities": find_str(("utilitiesincluded", "utilities")),
        "laundry": find_str(("laundry",)),
        "floor": find_scalar(("floornumber", "floor"), lambda v: _small_int(v, 0, 200)),
        "subway": find_list(("subway", "transit", "nearbytransit")),
        "amenities": find_list(("amenit", "feature", "buildingfeature")),
        "description": find_str(("description",), minlen=20),
        "fees": None,  # left null unless a structured fee node is confidently found
    }

    # A structured "fees" node, if one is present as a dict/list under a fee key.
    for r in roots:
        for k, v in _walk(r):
            if _key_matches(k, ("fees",)) and isinstance(v, (dict, list)) and v:
                detail_only["fees"] = v
                break
        if detail_only["fees"] is not None:
            break

    for k, v in detail_only.items():
        if v is not None:
            listing[k] = v

    return [listing] if url else [listing]  # always return the single detail listing


# --------------------------------------------------------------------------- #
#  Public: parse_page                                                          #
# --------------------------------------------------------------------------- #
# A StreetEasy SEARCH address (/for-rent/..., /for-sale/...) is never ONE listing.
_SEARCH_PATH = re.compile(r"^/(for-rent|for-sale)(/|[?#]|$)", re.I)


def is_search_url(url) -> bool:
    """True for a StreetEasy search address — the page lists places, it is not one."""
    return bool(_SEARCH_PATH.match(re.sub(r"^https?://[^/]+", "", str(url or "").strip(), flags=re.I)))


def parse_page(html, url, kind="auto"):
    """Parse captured StreetEasy HTML into a list of Nest-shaped listing dicts.

    SEARCH page -> many listings.  DETAIL page -> exactly one.
    Selection is content-driven; `kind` ("search"/"detail"/"auto") is an override
    hint. Never raises on malformed input -> returns [] instead.

    G15.3: in auto mode a search address never goes to the detail parser, even when
    the page has no listing cards (the wide-map view): that used to invent one "place"
    whose url is the search page, whose address is some featured building and whose
    rent is unknown (stored as 0), which then ranked as a strong, within-budget match (I2).
    """
    try:
        html = html or ""
        soup = _soup(html)
        has_cards = bool(soup.select('[data-testid="listing-card"]'))

        k = (kind or "auto").lower()
        if k == "search":
            go_detail = False
        elif k == "detail":
            go_detail = True
        else:  # auto
            go_detail = not has_cards and not is_search_url(url)

        if go_detail:
            return _parse_detail(html, url, capture_kind="detail")
        return _parse_search(html, url, capture_kind="search")
    except Exception:
        # Honesty + robustness: a bad page yields nothing, never a crash.
        return []


# --------------------------------------------------------------------------- #
#  Rendering (warm card grid — reuses discover.py's proven CSS, English-only)  #
# --------------------------------------------------------------------------- #
def _esc(s):
    return _html.escape(str(s)) if s is not None else ""


def _fmt_money(n):
    try:
        return "${:,}".format(int(n))
    except Exception:
        return None


def _true_upfront(r):
    """Compact 'true upfront' line when a detail capture supplied real cost bits."""
    parts = []
    rent = r.get("rent")
    if rent:
        parts.append("rent {}".format(_fmt_money(rent)))
    dep = r.get("deposit")
    if dep:
        parts.append("deposit {}".format(_fmt_money(dep)))
    fee = r.get("tenant_broker_fee")
    if fee:
        parts.append("broker fee {}".format(_fmt_money(fee)))
    neff = r.get("net_effective_rent")
    if neff:
        parts.append("net effective {}".format(_fmt_money(neff)))
    if r.get("is_no_fee") is True and not fee:
        parts.append("no broker fee")
    if r.get("is_rent_stabilized") is True:
        parts.append("rent-stabilized")
    # Only show the line when a DETAIL capture actually added fee/deposit info.
    has_detail_cost = any(r.get(k) is not None for k in
                          ("deposit", "tenant_broker_fee", "fees", "net_effective_rent"))
    if not has_detail_cost:
        return ""
    if not parts:
        return ""
    return '<div class="upfront">\U0001F4B0 True upfront: {}</div>'.format(_esc(" + ".join(parts)))


def _card_html(r):
    img = r.get("image")
    media = ('<img src="{}" loading="lazy" alt="listing photo">'.format(_esc(img))
             if img else '<div class="noimg">\U0001F3D9️</div>')

    badges = ""
    if r.get("featured"):
        badges += '<span class="badge feat">Featured</span>'
    if r.get("is_no_fee") is True:
        badges += '<span class="badge nofee">No&nbsp;fee</span>'

    price = _fmt_money(r.get("rent")) or "—"
    b = r.get("beds")
    bed = "Studio" if b == 0 else ("{} bd".format(b) if b is not None else "— bd")
    bath = "{} ba".format(r["baths"]) if r.get("baths") is not None else "— ba"
    sq = " · {:,} ft²".format(r["sqft"]) if r.get("sqft") else ""

    maps = ""
    if r.get("lat") is not None and r.get("lng") is not None:
        maps = ('<a class="pin" target="_blank" rel="noopener" '
                'href="https://www.google.com/maps/search/?api=1&query={},{}">\U0001F4CD map</a>'
                .format(r["lat"], r["lng"]))

    kind = r.get("capture_kind") or "search"
    hood_line = ((r.get("property_type") or "")
                 + (" · " if r.get("property_type") and r.get("neighborhood") else "")
                 + (r.get("neighborhood") or ""))

    upfront = _true_upfront(r)

    return (
        '<article class="card" data-price="{price}" data-beds="{beds}">\n'
        '  <div class="media">{media}{badges}</div>\n'
        '  <div class="body">\n'
        '    <div class="price">{pricetxt} <span class="mo">/mo base</span></div>\n'
        '    <div class="specs">{bed} · {bath}{sq}</div>\n'
        '    <a class="addr" href="{url}" target="_blank" rel="noopener">{addr}</a>\n'
        '    <div class="hood">{hood}</div>\n'
        '    {upfront}\n'
        '    <div class="foot"><span class="broker">{broker}</span>{maps}</div>\n'
        '    <div class="src">captured via {kind}</div>\n'
        '  </div>\n'
        '</article>'
    ).format(
        price=(r.get("rent") or 0),
        beds=(b if b is not None else -1),
        media=media, badges=badges,
        pricetxt=price, bed=bed, bath=bath, sq=sq,
        url=_esc(r.get("url") or "#"),
        addr=_esc(r.get("address") or "—"),
        hood=_esc(hood_line),
        upfront=upfront,
        broker=_esc(r.get("listed_by") or ""),
        maps=maps, kind=_esc(kind),
    )


_HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nest · Candidates</title>
<style>
 :root{--bg:#FBF7F0;--card:#fff;--ink:#2B2724;--mut:#8A8178;--line:#ECE4D8;
   --accent:#C2673F;--sage:#6E8B74;--shadow:0 1px 2px rgba(43,39,36,.06),0 6px 18px rgba(43,39,36,.06)}
 *{box-sizing:border-box}
 body{margin:0;background:var(--bg);color:var(--ink);
   font-family:-apple-system,"Segoe UI",Roboto,"Helvetica Neue",sans-serif}
 header{padding:28px 22px 14px;max-width:1200px;margin:0 auto}
 h1{margin:0 0 4px;font-size:24px;letter-spacing:.2px}
 .sub{color:var(--mut);font-size:14px;line-height:1.6}
 .note{background:#FDF3E7;border:1px solid #F2D9B8;color:#8a5a2b;border-radius:10px;
   padding:10px 12px;margin:12px 0;font-size:13px;line-height:1.6}
 .bar{display:flex;gap:8px;align-items:center;margin:12px 0 4px;flex-wrap:wrap}
 .bar span{color:var(--mut);font-size:13px}
 button.sort{background:#fff;border:1px solid var(--line);border-radius:8px;padding:6px 12px;
   font-size:13px;cursor:pointer;color:var(--ink)}
 button.sort:hover{border-color:var(--accent);color:var(--accent)}
 button.sort.on{background:var(--accent);border-color:var(--accent);color:#fff}
 .grid{max-width:1200px;margin:6px auto 60px;padding:0 22px;
   display:grid;gap:18px;grid-template-columns:repeat(auto-fill,minmax(270px,1fr))}
 .card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;
   box-shadow:var(--shadow);display:flex;flex-direction:column;transition:transform .12s,box-shadow .12s}
 .card:hover{transform:translateY(-2px);box-shadow:0 3px 6px rgba(43,39,36,.08),0 12px 28px rgba(43,39,36,.10)}
 .media{position:relative;aspect-ratio:4/3;background:#F1E9DC}
 .media img{width:100%;height:100%;object-fit:cover;display:block}
 .noimg{width:100%;height:100%;display:flex;align-items:center;justify-content:center;font-size:38px;opacity:.5}
 .badge{position:absolute;top:10px;font-size:11px;font-weight:600;padding:3px 8px;border-radius:6px;color:#fff}
 .badge.feat{left:10px;background:rgba(43,39,36,.78)}
 .badge.nofee{right:10px;background:var(--sage)}
 .body{padding:13px 14px 14px;display:flex;flex-direction:column;gap:5px}
 .price{font-size:20px;font-weight:700}
 .price .mo{font-size:12px;font-weight:400;color:var(--mut)}
 .specs{font-size:13.5px;color:#5f574e}
 .addr{font-size:14.5px;font-weight:600;color:var(--accent);text-decoration:none;line-height:1.35}
 .addr:hover{text-decoration:underline}
 .hood{font-size:12.5px;color:var(--mut)}
 .upfront{font-size:12px;color:#6b4a2b;background:#FBEEDD;border:1px solid #F0D9BC;
   border-radius:8px;padding:5px 8px;line-height:1.4}
 .foot{display:flex;justify-content:space-between;align-items:center;margin-top:2px;
   border-top:1px solid var(--line);padding-top:8px}
 .broker{font-size:11.5px;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:65%}
 .pin{font-size:11.5px;color:var(--sage);text-decoration:none}
 .src{font-size:11px;color:#a89e91;margin-top:2px}
</style></head><body>
<header>
 <h1>\U0001FAB9 Nest · Candidates</h1>
 <div class="sub">__SUB__</div>
 <div class="note">These candidates come from pages you loaded in your own browser
   (extension / bookmarklet / Save-As). Search cards give rent / beds-baths / address /
   geo / broker / photo. The <b>true fee breakdown, deposit, no-fee truth,
   rent-stabilized status and amenities</b> come from detail-page captures and appear
   as a "true upfront" line when available. Unknown fields are left blank
   (we never invent data).</div>
 <div class="bar"><span>Sort:</span>
   <button class="sort on" data-k="default">Default</button>
   <button class="sort" data-k="price-asc">Price ↑</button>
   <button class="sort" data-k="price-desc">Price ↓</button>
   <button class="sort" data-k="beds-desc">Beds: most → fewest</button>
 </div>
</header>
<main class="grid" id="grid">
"""

_TAIL = """
</main>
<script>
 var grid=document.getElementById('grid');
 var cards=[].slice.call(grid.children);
 var orig=cards.slice();
 function sortBy(k){
   var a=cards.slice();
   if(k==='price-asc')a.sort(function(x,y){return (+x.dataset.price||1e9)-(+y.dataset.price||1e9);});
   else if(k==='price-desc')a.sort(function(x,y){return (+y.dataset.price||0)-(+x.dataset.price||0);});
   else if(k==='beds-desc')a.sort(function(x,y){return (+y.dataset.beds)-(+x.dataset.beds);});
   else a=orig;
   a.forEach(function(c){grid.appendChild(c);});
 }
 [].forEach.call(document.querySelectorAll('button.sort'),function(b){
   b.onclick=function(){
     [].forEach.call(document.querySelectorAll('button.sort'),function(x){x.classList.remove('on');});
     b.classList.add('on');sortBy(b.dataset.k);
   };
 });
</script>
</body></html>"""


def render_html(listings, out_path, meta=None):
    """Render the warm card grid to `out_path`. `meta` may carry {total, last_capture}."""
    listings = listings or []
    meta = meta or {}
    when = datetime.now().strftime("%Y-%m-%d %H:%M")
    total = meta.get("total", len(listings))
    n_detail = sum(1 for r in listings if (r.get("capture_kind") == "detail"))
    last = meta.get("last_capture")

    sub = "{} candidates · {} enriched from detail pages · generated {}".format(
        total, n_detail, when)
    if last:
        sub += " · last capture: {}".format(_esc(last))

    head = _HEAD.replace("__SUB__", _esc(sub))
    body = "\n".join(_card_html(r) for r in listings)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(head + body + _TAIL)


# --------------------------------------------------------------------------- #
#  Self-test against the saved real search page (run directly)                 #
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    raw = os.path.join(here, "search_raw.html")
    if os.path.exists(raw):
        with open(raw, "r", encoding="utf-8", errors="replace") as f:
            html = f.read()
        rows = parse_page(html, "https://streeteasy.com/for-rent/upper-west-side", "auto")
        print("search parse -> {} listings".format(len(rows)))
        for r in rows[:3]:
            print("  ", r.get("rent"), r.get("beds"), r.get("address"),
                  "| geo", r.get("lat"), r.get("lng"))
        out = os.path.join(here, "_se_parser_selftest.html")
        render_html(rows, out, {"total": len(rows)})
        print("rendered ->", out)
    else:
        print("no search_raw.html to self-test against")
