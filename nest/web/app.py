"""FastAPI application: routes wiring the heart loop together.

    set preferences -> add/paste listings -> score & rank -> compare
        -> feedback (like/reject/save/undecided + reason) -> flows back -> record

Every route is a thin adapter over ``repository`` / ``services`` / ``feedback``.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from html import escape as html_escape
from contextlib import asynccontextmanager
from math import ceil
from typing import Optional
from urllib.parse import urlencode

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from .. import databases, db, harvest, services, suggestions
from ..config import APP_NAME, BASE_DIR, DATA_DIR, STATIC_DIR, TEMPLATES_DIR, get_secret
from ..feedback import REASON_MAX_CHARS, apply_feedback
from ..models import FEEDBACK_KINDS, PREFERENCE_TIERS, SUGGESTION_TAGS, Listing, utcnow_iso
from ..repository import Repository
from ..seed import DEFAULT_SETTINGS, ensure_seeded, load_samples
from ..sources import available_discovery_sources, available_sources, get_source
from . import auth

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Seed default preferences + NYC placeholder settings on first run (never
    # clobbers Alyssa's edits). No samples — her data stays clean.
    ensure_seeded(Repository())
    auth.warn_if_weak_token()
    # G15.3: the one-time, marker-gated derivation of scoring signals the store already
    # holds (+ the fake 'rental' unit re-link), then a rescore. A no-op after its first
    # run; it swallows + logs its own failures, and this guard makes sure no failure
    # can ever keep the app from starting.
    try:
        services.run_g15_3_startup(Repository())
    except Exception:
        import logging
        logging.getLogger("nest").exception("G15.3 startup step failed")
    # G16: the one-time unit-identity migration (safety backup first; a no-op afterwards).
    try:
        services.run_g16_startup(Repository())
    except Exception:
        import logging
        logging.getLogger("nest").exception("G16 startup step failed")
    # G18: the one-time note-evidence pass (rules + map estimate, $0, never an LLM call; it
    # waits for G15.3/G16 and takes its own safety backup; a no-op once run for these rules).
    try:
        services.run_g18_startup(Repository())
    except Exception:
        import logging
        logging.getLogger("nest").exception("G18 startup step failed")
    # G17: the active dataset's identity, and its ids kept above every other dataset's.
    databases.startup()
    yield


app = FastAPI(title=f"{APP_NAME} — apartment finder for Alyssa", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# G9: the local raw-capture archive (detail pages the human loaded in their own
# browser). Present in local dev; absent on the deploy hub (which captures live).
_ARCHIVE_DIR = BASE_DIR / "data_test" / "captures"


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------
def _money(value) -> str:
    try:
        return f"${float(value):,.0f}"
    except (TypeError, ValueError):
        return "—"


templates.env.filters["money"] = _money
templates.env.globals["app_name"] = APP_NAME
templates.env.globals["tiers"] = PREFERENCE_TIERS
templates.env.globals["reason_max_chars"] = REASON_MAX_CHARS   # the feedback reason's one-line limit

# Fields the intake form exposes as select options.
LAUNDRY_OPTIONS = ["unknown", "in_unit", "in_building", "none"]
WALKUP_OPTIONS = ["unknown", "elevator", "walkup"]
TRISTATE_OPTIONS = ["unknown", "yes", "no"]

# One-click capture bookmarklet (North Star M3; the non-abusive floor holds): runs
# in the StreetEasy page the user is viewing, reads the ALREADY-RENDERED HTML, and
# POSTs it to the configured Nest endpoint for se_parser to parse. It never fetches
# StreetEasy from code and defeats no anti-bot check — a human loaded the page.
# G6.1 T3: the endpoint is configurable (default the Railway hub, switchable to local),
# so the SAME bookmarklet works cross-device — captures flow to the hub from any device.
DEFAULT_CAPTURE_ENDPOINT = "http://127.0.0.1:8000/capture"


def build_bookmarklet(endpoint: str, token: Optional[str] = None) -> str:
    """The bookmarklet's javascript: URL. G15.3: when ``token`` is given (access control is
    on AND the viewer is logged in; it is the capture-only key, auth.capture_value) the fetch
    carries it as an X-Nest-Token header; with no token the request is exactly the pre-G15.3
    one. Values are embedded via json.dumps (safe JS string literals); '%' is escaped last
    because a browser percent-decodes a javascript: URL before running it. A 401 gets the
    bookmarklet's OWN advice (log in and drag a fresh one — the server's 401 text is written
    for the extension's Options page); any other reply that is not ok is shown verbatim; only
    a request that never reached a server falls back to the 'could not reach' hint."""
    ep = json.dumps((endpoint or DEFAULT_CAPTURE_ENDPOINT).strip())   # safe JS string literal
    hdrs = "{'Content-Type':'application/json'"
    if token:
        hdrs += ",'X-Nest-Token':" + json.dumps(token)
    hdrs += "}"
    js = (
        "javascript:(function(){"
        "var EP=" + ep + ";var got=false;"
        "var P={url:location.href,title:document.title,kind:'auto',"
        "html:document.documentElement.outerHTML};"
        "function fb(){alert('Nest capture: could not reach '+EP+'. Make sure that server is "
        "running and reachable, then retry \\u2014 or install the browser extension, or save "
        "the page (Ctrl+S) and import it.');}"
        "try{fetch(EP,{method:'POST',mode:'cors',"
        "headers:" + hdrs + ",body:JSON.stringify(P)})"
        ".then(function(r){got=true;return r.json().catch(function(){return null;}).then(function(j){"
        "if(!r.ok){if(r.status===401){throw new Error('Nest refused this bookmarklet\\u2019s access key "
        "(missing or out of date) \\u2014 log in on Nest\\u2019s Capture page and drag a fresh "
        "bookmarklet.');}throw new Error((j&&j.error)?j.error:('server HTTP '+r.status));}return j;});})"
        ".then(function(j){var a=(j&&j.added!=null)?j.added:'?';var e=(j&&j.enriched!=null)?j.enriched:0;"
        "var t=(j&&j.total!=null)?j.total:'?';"
        "var d=(j&&j.database)?(' in “'+j.database+'”'):'';"
        "if(j&&j.database_warning){d+=' — WARNING: '+j.database_warning;}"
        "alert('Nest captured: +'+a+' new, '+e+' enriched. Total '+t+d+'. See your Listings.');})"
        ".catch(function(err){if(got){alert('Nest capture failed: '+((err&&err.message)?err.message:err));}"
        "else{fb();}});}catch(e){fb();}})();"
    )
    return js.replace("%", "%25")


def _capture_endpoint(settings: Optional[dict] = None) -> str:
    settings = settings if settings is not None else repo().get_settings()
    return settings.get("capture_endpoint") or DEFAULT_CAPTURE_ENDPOINT


def _endpoint_is_local(endpoint: str) -> bool:
    from urllib.parse import urlsplit
    try:
        host = (urlsplit(endpoint).hostname or "").lower()
    except ValueError:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _viewer_bookmarklet(request: Request, endpoint: str) -> dict:
    """G15.3: the ONE bookmarklet builder for /capture and /intake (both use the configured
    capture_endpoint — /intake used to hard-wire 127.0.0.1). With access control on, only a
    logged-in viewer gets a bookmarklet, and it carries the capture-only key derived from the
    token (auth.capture_value — never the token itself, since a bookmarklet runs inside the
    StreetEasy page); a logged-out viewer gets None (the page shows a log-in note instead).
    Returns {href, carries_token}."""
    token = auth.access_token()
    if token is None:
        return {"href": build_bookmarklet(endpoint), "carries_token": False}
    if auth.verify(request):
        return {"href": build_bookmarklet(endpoint, token=auth.capture_value(token)), "carries_token": True}
    return {"href": None, "carries_token": False}


# A page that embeds the token (a logged-in viewer's bookmarklet) must never be cached.
_NO_STORE = {"Cache-Control": "private, no-store"}

# CORS is scoped to the /capture route only, and only for the StreetEasy origins the
# bookmarklet / extension post from (origin-based, so it works whether the request
# lands on the local server or the Railway hub — the extension runs on streeteasy.com).
_CAPTURE_ORIGINS = {"https://streeteasy.com", "https://www.streeteasy.com"}

# G6.1 T3: a light, generous per-IP rate limit on the /capture write endpoint — it bounds a
# flood's DB / dedup cost. G15.3: /capture now also needs the access token when one is set.
# In-memory (one worker).
_RATE_WINDOW = 60.0
_RATE_MAX = 120
_rate_hits: dict = {}


def _rate_ok(ip: str) -> bool:
    now = time.time()
    q = _rate_hits.setdefault(ip or "?", [])
    cutoff = now - _RATE_WINDOW
    while q and q[0] < cutoff:
        q.pop(0)
    if len(q) >= _RATE_MAX:
        return False
    q.append(now)
    return True


def _capture_url(data: dict):
    """Shape guard for /capture: a plausible StreetEasy capture is a streeteasy.com url with
    non-empty page html. Returns (url, error) — exactly one is None.

    G15.3 (the Import fix): the Save-As import posts ``url: ''`` (a browser cannot know where a
    saved file came from), which this guard used to reject EVERY time. When the posted url is
    empty or not a StreetEasy address, the page's own address is DERIVED from the html (Chrome's
    'saved from url' comment, the canonical link, og:url, an ld+json url) — read from the file,
    never guessed — and only a https://(www.)streeteasy.com address is ever accepted."""
    from ..sources import se_url

    url = str(data.get("url") or "").strip()
    html = data.get("html") or ""
    if not str(html).strip():
        return None, "not a StreetEasy capture (need a streeteasy.com url + page html)"
    if se_url.is_streeteasy_url(url):
        return url, None
    derived = se_url.derive_streeteasy_url(str(html))
    if derived:
        return derived, None
    if not url:
        return None, ("Couldn't find the StreetEasy address inside this file — re-save the page "
                      "with 'Webpage, Complete' or use the extension.")
    return None, "not a StreetEasy capture (need a streeteasy.com url + page html)"


def _apply_capture_cors(response, request, preflight=False):
    origin = request.headers.get("origin")
    if origin in _CAPTURE_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    # G15.3: the bookmarklet sends its access token as X-Nest-Token (a non-simple header).
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Nest-Token"
    if preflight:
        # Chrome Private Network Access: let a public page reach this loopback server.
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


# ---------------------------------------------------------------------------
# G15.3 access control — the ONE choke point (rules + route table live in auth.py).
# ---------------------------------------------------------------------------
@app.middleware("http")
async def access_gate(request: Request, call_next):
    """Classify every request (auth.classify) and, when NEST_ACCESS_TOKEN is set, refuse a
    locked one that carries no valid credential: an HTML GET/HEAD is sent to /login (and back
    after), anything else gets a 401 JSON; POST /capture's 401 carries CORS headers so the
    bookmarklet / extension can show why. Repeated WRONG header tokens from one client address
    are throttled (429); a valid credential is checked first and never throttled, so strangers
    sharing a proxy address cannot lock the maker out. With no token configured this is a
    pass-through — everything is open —
    except that a maker-tool POST sent by ANOTHER site is refused (403) whether or not access
    control is on: a local instance runs open, so a cross-site form could otherwise make it
    spend money, write keys, or send NEST_HUB_TOKEN to a hub URL the form names."""
    path = request.scope.get("path") or "/"
    policy = auth.classify(request.method, path)
    if (policy == auth.ADMIN and request.method not in ("GET", "HEAD", "OPTIONS")
            and not auth.same_origin(request)):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    if not auth.auth_enabled():
        return await call_next(request)
    if (policy == auth.PUBLIC or auth.verify(request)
            or (policy == auth.CAPTURE and auth.verify_capture(request))):   # the bookmarklet's key
        return await call_next(request)
    presented = auth.presented_token(request)
    if presented is not None and not auth.TOKEN_FAIL_LIMIT.hit(auth.client_key(request)):
        resp = JSONResponse({"ok": False, "error": "too many wrong access tokens — wait a minute"},
                            status_code=429)
    else:
        if policy == auth.CAPTURE:
            resp = JSONResponse({"ok": False, "error": auth.CAPTURE_401_MESSAGE}, status_code=401)
        elif request.method in ("GET", "HEAD") and auth.wants_html(request):
            qs = request.url.query
            nxt = auth.safe_next(path + ("?" + qs if qs else ""))
            return RedirectResponse("/login?" + urlencode({"next": nxt}), status_code=303)
        else:
            resp = JSONResponse({"ok": False, "error": "access token required"}, status_code=401)
        resp.headers["WWW-Authenticate"] = 'Bearer realm="nest"'
    if policy == auth.CAPTURE:
        resp = _apply_capture_cors(resp, request)
    return resp


# G17 review: a page carries the dataset it was rendered from (base.html adds ``_ds`` to every
# POST form and an X-Nest-Dataset header to htmx / fetch calls). EXACT paths exempt by design:
# captures (the extension sends no page dataset), switch / rename (they name their dataset by
# id), logging in and out, a note to the maker (kept, and filed with the page's dataset), and
# the paste parser (it writes nothing). Everything else from another dataset's page is refused.
_DATASET_EXEMPT = frozenset({"/capture", "/preferences/databases/switch", "/preferences/databases/rename",
                             "/login", "/logout", "/suggestions", "/intake/paste"})


def _stale_dataset(request: Request, page_ds: str) -> Response:
    """A write sent from a page of another dataset: refused, nothing saved (I2)."""
    now = databases.current_label()
    text = (f"The dataset changed to '{now}' since this page was loaded, so nothing was saved. "
            "Reload the page and try again.")
    if auth.wants_html(request):
        from urllib.parse import urlsplit
        ref = urlsplit(request.headers.get("referer") or "/")
        back = auth.safe_next(ref.path + (("?" + ref.query) if ref.query else ""))
        body = ("<!doctype html><meta charset='utf-8'><title>Dataset changed</title>"
                "<link rel='stylesheet' href='/static/style.css'><main style='padding:24px'>"
                f"<div class='banner blocked'>{html_escape(text)}</div>"
                f"<p><a href='{html_escape(back)}'>Back to the page</a> &middot; "
                "<a href='/preferences/databases'>Datasets</a></p></main>")
        return HTMLResponse(body, status_code=409)
    return JSONResponse({"ok": False, "error": text, "dataset": now}, status_code=409)


@app.middleware("http")
async def pin_dataset(request: Request, call_next):
    """G17: resolve the active database ONCE per request and pin it for the request's whole
    duration (contextvars reach the endpoint and its worker thread), so a switch made by
    someone else mid-request can never split one capture across two databases. A write sent
    from a page that was rendered from ANOTHER dataset is refused before it reaches a route,
    so it can never act on a different apartment that happens to share an id."""
    with db.pinned(db.active_path()):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            path = request.url.path
            page_ds = request.query_params.get("_ds") or request.headers.get("x-nest-dataset")
            if page_ds and path not in _DATASET_EXEMPT:
                if page_ds != databases.current_id():
                    return _stale_dataset(request, page_ds)
        return await call_next(request)


def repo() -> Repository:
    return Repository()


# G6 navigation restructure (Variant B, two-tier "Layer Bands"). The old 8 flat
# links collapse into 4 groups; the persistent second row shows the active group's
# sub-pages. Group order is the primary bar order.
NAV_GROUPS = [
    {"key": "places", "label": "Places", "href": "/"},
    {"key": "add", "label": "Add", "href": "/capture"},
    {"key": "develop", "label": "Develop", "href": "/duplicates"},
    {"key": "preferences", "label": "Preferences", "href": "/preferences"},
]
# Which group a request path belongs to (first match wins; exact or one-segment-deeper).
_GROUP_PREFIXES = [
    ("develop", ("/duplicates", "/fossils", "/memory", "/develop")),
    ("add", ("/capture", "/search", "/import", "/intake", "/harvest")),
    ("preferences", ("/preferences",)),
    ("places", ("/", "/map", "/compare", "/listings")),
]


def _active_group(path: str) -> str:
    for key, prefixes in _GROUP_PREFIXES:
        for p in prefixes:
            if p == "/":
                if path == "/":
                    return key
            elif path == p or path.startswith(p + "/"):
                return key
    return "places"


def _nav_context(request: Request) -> dict:
    path = request.url.path
    group = _active_group(path)
    # The 'new suggestion' count powers the Inbox badge, which only appears in the
    # Develop tier-2 row — so only count there. Guarded: a nav helper must never
    # break a page render.
    inbox_new = 0
    if group == "develop":
        try:
            inbox_new = repo().count_suggestions("new")
        except Exception:
            inbox_new = 0
    qs = request.url.query
    return {
        "nav_groups": NAV_GROUPS,
        "active_group": group,
        "active_page": ("list" if path == "/" else "map" if path.startswith("/map")
                        else "top" if path.startswith("/top-picks") else ""),
        "lens_qs": ("?" + qs) if qs else "",
        "tell_from": path,
        "inbox_new": inbox_new,
        # G15.3: access control state for the nav locks + the footer Log in / Log out link.
        # is_admin is True whenever access control is off (everything is open then).
        "auth_enabled": auth.auth_enabled(),
        "is_admin": auth.verify(request),
        "login_href": "/login?" + urlencode({"next": auth.safe_next(path + (("?" + qs) if qs else ""))}),
        "dataset": _dataset_nav(),
    }


def _dataset_nav() -> dict:
    """G17: the chip in the navigation (R6). Guarded: a nav helper never breaks a page."""
    try:
        return databases.nav_state()
    except Exception:
        return {"label": "?", "pinned": False, "problem": "the dataset registry could not be read"}


def _ctx(request: Request, **kw) -> dict:
    base = {"request": request}
    base.update(_nav_context(request))
    base.update(kw)                                  # a route may override (e.g. lens_count)
    return base


def _breakdown_by_tier(score) -> dict:
    groups = {t: [] for t in PREFERENCE_TIERS}
    if score:
        for dim in score.breakdown:
            groups.setdefault(dim.get("tier", "nice"), []).append(dim)
    return groups


def _num(value):
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _provider_view(settings: dict) -> list:
    return [{
        "name": p.name, "label": p.label, "cost_tier": p.cost_tier,
        "requires_key": p.requires_key, "available": p.available(settings),
        "saves_listings": getattr(p, "saves_listings", True),
    } for p in available_discovery_sources()]


# ---------------------------------------------------------------------------
# Ranked listings (home)
# ---------------------------------------------------------------------------
# Sidebar sort options: label + a sort key over (listing, score) pairs. "fit" is
# the ranked default (services.ranked already orders blocked-last, fit-desc).
_SORT_LABELS = [("fit", "Best fit"), ("price_asc", "Price ↑"),
                ("price_desc", "Price ↓"), ("beds_desc", "Most beds"),
                ("recent", "Most recent")]
_SORT_KEYS = {
    # unknown/0 rent always sinks last, then order by the real rent.
    "price_asc": lambda p: ((p[0].rent or 0) == 0, p[0].rent or 0),
    "price_desc": lambda p: ((p[0].rent or 0) == 0, -(p[0].rent or 0)),
    "beds_desc": lambda p: (-(p[0].bedrooms or 0), -(p[0].rent or 0)),
}

# G7 T1: numbered pagination page size (calm grid — director's pick).
PER_PAGE = 18


def _page_window(page: int, pages: int, radius: int = 2) -> list:
    """A windowed page list for the numbered strip: first, last, and current ± radius,
    with None marking an ellipsis gap. Small page counts show every number."""
    if pages <= 7:
        return list(range(1, pages + 1))
    keep = {1, pages, page}
    for d in range(1, radius + 1):
        keep.add(page - d)
        keep.add(page + d)
    nums = sorted(p for p in keep if 1 <= p <= pages)
    seq, prev = [], 0
    for n in nums:
        if n - prev > 1:
            seq.append(None)
        seq.append(n)
        prev = n
    return seq


def _money_str(value) -> str:
    try:
        return "$" + format(int(float(value)), ",")
    except (TypeError, ValueError):
        return str(value)


def _active_chips(request: Request) -> list:
    """G7 T2: active-filter chips, each with a one-click-remove GET url (the current
    querystring MINUS that single value, page reset). A multi-valued hood drops only
    the ONE value, never the whole key. I5 — the active filters are visible + reversible."""
    qp = request.query_params

    def without(drop_key, drop_val=None) -> str:
        items = [(k, v) for k, v in qp.multi_items()
                 if k != "page" and not (k == drop_key and (drop_val is None or v == drop_val))]
        return "/?" + urlencode(items) if items else "/"

    chips = []
    if qp.get("price_min"):
        chips.append({"label": "≥ " + _money_str(qp["price_min"]), "url": without("price_min")})
    if qp.get("price_max"):
        chips.append({"label": "≤ " + _money_str(qp["price_max"]), "url": without("price_max")})
    if qp.get("beds_min"):
        chips.append({"label": "≥ " + qp["beds_min"] + " bd", "url": without("beds_min")})
    if qp.get("beds_max"):
        chips.append({"label": "≤ " + qp["beds_max"] + " bd", "url": without("beds_max")})
    if qp.get("max_deposit"):
        chips.append({"label": "deposit ≤ " + _money_str(qp["max_deposit"]), "url": without("max_deposit")})
    if qp.get("q"):
        chips.append({"label": "“" + qp["q"] + "”", "url": without("q")})
    if qp.get("area"):
        chips.append({"label": qp["area"], "url": without("area")})
    if qp.get("no_fee"):
        chips.append({"label": "No-fee", "url": without("no_fee")})
    if qp.get("verified_only"):
        chips.append({"label": "Verified only", "url": without("verified_only")})
    if qp.get("rent_stabilized_only"):
        chips.append({"label": "Rent-stabilized", "url": without("rent_stabilized_only")})
    for h in qp.getlist("hood"):
        if h.strip():
            chips.append({"label": h, "url": without("hood", h)})
    return chips


# ---------------------------------------------------------------------------
# gen9.1 — local-first photo serving + list / detail / map carousels
# ---------------------------------------------------------------------------
_MEDIA_DIR = DATA_DIR / "media"
CARD_PHOTOS = 8   # max photos in a list/map card carousel; the detail page shows all


@app.get("/media/{name}")
def media_file(name: str):
    """Serve a downloaded listing photo from the local media store. Path-safe: only a
    bare filename is accepted (no separators / '..'); a miss returns 404 so the client's
    data-fallback quietly swaps in the original CDN url. Local-first serving (gen9.1)."""
    if not name or "/" in name or "\\" in name or os.path.basename(name) != name:
        return Response(status_code=404)
    path = _MEDIA_DIR / name
    if path.is_file():
        return FileResponse(str(path), headers={"Cache-Control": "public, max-age=604800"})
    return Response(status_code=404)


def _photos_for(repo_, listing, gmap=None, limit=None):
    """[{local, url}] for a listing: variant='gallery' photos (local-first, capped at
    ``limit``; None = all), else the single search thumbnail. ``gmap`` is a pre-fetched
    {id: media} batch (list/map); when None we fetch this one listing (detail)."""
    if gmap is None:
        gmap = repo_.gallery_photos([listing.id], per_limit=limit)
    photos = [{"local": services.media_web_src(m["local_path"]), "url": m["source_url"],
               "media_id": m.get("media_id")}                       # G14: carry the media_id join key
              for m in (gmap.get(listing.id) or [])]
    if not photos:
        url = listing.attributes.get("image")
        if url:
            photos = [{"local": services.media_web_src(listing.attributes.get("image_local")),
                       "url": url, "media_id": None}]     # thumbnail fallback has no media row to join
    return photos


def _hydrate_cards(r, rows, key="listing"):
    """G15/G15.2: attach card photos + the four tri-state chips to each list row, AFTER the ranking is
    frozen (display-only, never a score/rank input).

    Photos are fetched and rendered UNCAPPED (G15.2): the photo-forward preview rotates ALL of a
    listing's photos, and the 'n / N' counter must state the real total — a CARD_PHOTOS-capped list
    would make the counter claim a 28-photo gallery has 8 (an I2 over-claim). The extra slides cost
    nothing on load: only the cover carries a real src, the rest are deferred (data-src) until the
    rotation or a manual move reaches them. Vision-profiled listings are reordered interior-first;
    the others keep their original order."""
    from . import chips as _chips
    from ..vision import present as _present

    gmap = r.gallery_photos([row[key].id for row in rows], per_limit=None)
    conn = r._conn()
    try:
        for row in rows:
            listing = row[key]
            photos = _photos_for(r, listing, gmap=gmap, limit=None)
            if _present._profile(listing) is not None:
                photos = _present.interior_first(photos, _present.room_by_media(conn, listing.id))
            row["photos"] = photos
            row["vision"] = _present.card_view(listing)
            row["chips"] = _chips.chip_states(listing)
            row["gap_count"] = _chips.gap_count(row["chips"])
    finally:
        conn.close()


# G11 Track A — a no-auth welcome/splash. Comics are auto-discovered from the folder at
# request time, so the director can drop images in with no code change. Empty folder ->
# a graceful branded greeting (never a broken image). First-visit greeting is a tiny
# client-side redirect (base.html), so server routes + tests are unchanged.
_WELCOME_DIR = STATIC_DIR / "welcome"
_WELCOME_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


@app.get("/welcome", response_class=HTMLResponse)
def welcome(request: Request):
    import random

    import urllib.parse

    comics = []
    if _WELCOME_DIR.is_dir():
        # URL-encode the filename (comics may have spaces/commas, e.g. "ChatGPT Image ....png")
        comics = sorted("/static/welcome/" + urllib.parse.quote(p.name)
                        for p in _WELCOME_DIR.iterdir()
                        if p.is_file() and p.suffix.lower() in _WELCOME_EXTS)
        random.shuffle(comics)                       # fresh random order each visit
    teaser = _teaser_picks(repo(), 3)                # G13: a small honest "Your top picks" strip
    return templates.TemplateResponse(request, "welcome.html",
                                      {"request": request, "app_name": APP_NAME,
                                       "renter": "Alyssa", "comics": comics, "teaser": teaser})


def _teaser_picks(r, n=3):
    """The welcome/teaser subset: top picks with NO red flag (the highest-visibility surface
    stays clean — the universal honesty graft), each still carrying its coverage caveat."""
    from .. import recommend
    from ..vision import present as _present

    data = recommend.top_picks(r, n=8)
    clean = [p for p in data["picks"] if not any(f.get("level") == "red" for f in p["downsides"])]
    picks = clean[:n]
    gmap = r.gallery_photos([p["listing"].id for p in picks], per_limit=1) if picks else {}
    # G14: welcome is a POSITIVE-ONLY projection — only a warm "you'll see inside" string is ever
    # attached; no marker / gap / red_flag field enters the welcome context (a warning cannot leak).
    conn = r._conn()
    try:
        for p in picks:
            p["photos"] = _photos_for(r, p["listing"], gmap=gmap, limit=1)
            p["welcome_note"] = _present.welcome_note(conn, p["listing"])
    finally:
        conn.close()
    return picks


@app.get("/top-picks", response_class=HTMLResponse)
def top_picks_page(request: Request, sort: str = "smart"):
    """G13 Top Picks — a curated, honest top-N over the shrunk fit (trust-first + diversified),
    excluding blocked/rejected/unmet-must/over-budget, each with reasons, downsides, coverage
    caveat, and both links (Nest detail + the external listing)."""
    from .. import recommend

    r = repo()
    data = recommend.top_picks(r, n=12, sort=("fit" if sort == "fit" else "smart"))
    # G14/G15: attach reordered photos + read-side vision + tri-state chips AFTER the ranking is
    # frozen (recommend never sees any of it — the boundary red-line).
    gmap = r.gallery_photos([p["listing"].id for p in data["picks"]], per_limit=None)
    from ..vision import present as _present
    from . import chips as _chips
    conn = r._conn()
    try:
        for p in data["picks"]:
            listing = p["listing"]
            photos = _photos_for(r, listing, gmap=gmap, limit=None)
            if _present._profile(listing) is not None:
                photos = _present.interior_first(photos, _present.room_by_media(conn, listing.id))
            p["photos"] = photos[:CARD_PHOTOS]
            p["vision"] = _present.listing_view(conn, listing, with_photos=False)   # rooms_shown/gaps/marker
            p["chips"] = _chips.chip_states(listing)
            p["gap_count"] = _chips.gap_count(p["chips"])
    finally:
        conn.close()
    return templates.TemplateResponse(request, "top_picks.html", _ctx(
        request, data=data, sort=sort))


@app.get("/", response_class=HTMLResponse)
def home(request: Request, status: str = "shortlist",
         price_min: str = "", price_max: str = "",
         beds_min: str = "", beds_max: str = "",
         area: str = "", q: str = "", no_fee: bool = False, sort: str = "fit",
         verified_only: bool = False, rent_stabilized_only: bool = False,
         max_deposit: str = "", hood: list[str] = Query(default=[]), page: int = 1):
    r = repo()
    statuses = _statuses_for(status)
    # G7 T2: the numeric filters arrive as STRINGS, so a blank field ("") coerces to
    # None via _num() instead of raising FastAPI's 422 (the "confirm with a blank field
    # -> error" bug). Tri-state semantics are UNCHANGED — an unknown value still never
    # passes a positive filter and is never bucketed as false.
    pmin, pmax, bmin, bmax, mdep = (_num(price_min), _num(price_max),
                                    _num(beds_min), _num(beds_max), _num(max_deposit))
    filters = {}
    if pmin is not None:
        filters["price_min"] = pmin
    if pmax is not None:
        filters["price_max"] = pmax
    if bmin is not None:
        filters["beds_min"] = bmin
    if bmax is not None:
        filters["beds_max"] = bmax
    if area and area.strip():
        filters["area"] = area.strip()
    if q and q.strip():
        filters["q"] = q.strip()
    if no_fee:
        filters["no_fee"] = True
    if verified_only:
        filters["verified_only"] = True
    if rent_stabilized_only:
        filters["rent_stabilized_only"] = True
    if mdep is not None:
        filters["max_deposit"] = mdep
    hoods = [h for h in hood if h and h.strip()]
    if hoods:
        filters["neighborhoods"] = hoods

    # ranked_grouped folds high-confidence duplicates into one primary card (G4);
    # folding runs AFTER filtering, so a filtered-out member is simply absent.
    rows = services.ranked_grouped(r, statuses=statuses, filters=filters or None)
    # G7 T1 honesty: order the WHOLE folded set, THEN slice — so blocked listings stay
    # last GLOBALLY, not just last-on-their-page. Two STABLE sorts: the chosen sort
    # first, then a stable blocked-last pass that preserves it within each group (fixes
    # the latent bug where 'recent'/price/beds re-sorting interleaved blocked rows).
    if sort == "recent":
        rows.sort(key=lambda row: row["listing"].created_at or "", reverse=True)
    elif sort in _SORT_KEYS:
        rows.sort(key=lambda row: _SORT_KEYS[sort]((row["listing"], row["score"])))
    rows.sort(key=lambda row: bool(row["score"] and row["score"].blocked))  # blocked last, globally

    n_dupes = sum(1 for row in rows if row.get("fold")) + sum(
        len(row.get("suggestions") or []) for row in rows)

    # G7 T1: numbered pagination over the FOLDED rows (a fold is one row) — the count is
    # the honest folded total; blocked clusters land on the final page, never page 1.
    total = len(rows)
    pages = max(1, ceil(total / PER_PAGE))
    page = max(1, min(page, pages))
    page_rows = rows[(page - 1) * PER_PAGE: page * PER_PAGE]
    # gen9.1: hydrate up to CARD_PHOTOS gallery photos per visible card (one batched
    # query), local-first with a CDN fallback — only the paginated slice, never all 619.
    _hydrate_cards(r, page_rows)   # G15: reordered photos + tri-state chips (post-freeze, display-only)
    qp = [(k, v) for k, v in request.query_params.multi_items() if k != "page"]
    pager = {"page": page, "pages": pages, "total": total, "per_page": PER_PAGE,
             "qs": urlencode(qp), "params": qp, "window": _page_window(page, pages)}
    # G15.2: the photo-forward preview (V2 — hover on desktop, tap on touch) is the Human's Pick and
    # is now the card's default behavior; the V1 button variant and the try-each toggle are fossilized
    # (see evolution/G15.2-fossil-V1-button.md). The card carousel always ships the V2 interaction.
    return templates.TemplateResponse(request, "listings.html", _ctx(
        request, rows=page_rows, status=status,
        filters={"price_min": price_min, "price_max": price_max,
                 "beds_min": beds_min, "beds_max": beds_max, "area": area,
                 "q": q, "no_fee": no_fee, "hoods": hoods, "sort": sort,
                 "verified_only": verified_only, "rent_stabilized_only": rent_stabilized_only,
                 "max_deposit": max_deposit},
        facets=r.facets(statuses), sort_labels=_SORT_LABELS, n_dupes=n_dupes,
        settings=r.get_settings(), have_any=r.count_listings() > 0,
        lens_count=total, pager=pager, chips=_active_chips(request),
        clear_url="/?status=" + status,
        # G7 T4: quiet "you suggested this — it's live now" ribbon for shipped-but-unacked.
        shipped_acks=[{"id": s.id,
                       "summary": (s.body[:90] + "…") if (s.body and len(s.body) > 90)
                       else (s.body or "your quick feedback")}
                      for s in r.suggestions_awaiting_ack()],
    ))


def _int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Deduplication review (G4 Track A)
# ---------------------------------------------------------------------------
@app.get("/duplicates", response_class=HTMLResponse)
def duplicates(request: Request):
    from ..domain import dedup

    r = repo()
    info = services.compute_dedup(r)
    by_id = {l.id: l for l in info["active"]}
    scores = {l.id: r.latest_score(l.id) for l in info["active"]}
    facts = info.get("facts") or {}

    def evidence(l):
        """G16: the facts a person compares before merging or dismissing a pair."""
        f = facts.get(l.id) or {}
        attrs = l.attributes or {}
        unit = dedup.unit_token(l) or ("" if f.get("provisional") else (f.get("unit_number") or ""))
        first, last = (f.get("first_seen") or "")[:10], (f.get("last_seen") or "")[:10]
        return {"unit": unit or "none", "rent": l.rent, "beds": l.bedrooms, "baths": attrs.get("baths"),
                "sqft": l.sqft, "broker": attrs.get("listed_by") or "", "se_id": f.get("se_id") or "",
                "seen": first if first == last else f"{first} to {last}", "locality": f.get("locality") or ""}

    groups = []
    for fold in info["folds"]:
        present = sorted((by_id[i] for i in fold if i in by_id),
                         key=lambda x: services.recency_key(facts, x), reverse=True)
        if len(present) < 2:
            continue
        _, conflicts = dedup.union_view(present)
        reasons = dedup.dup_confidence(present[0], present[1], fa=facts.get(present[0].id),
                                       fb=facts.get(present[1].id))[1]
        groups.append({
            "group_id": f"dg-{min(x.id for x in present)}",
            "members": [{"listing": x, "score": scores.get(x.id), "evidence": evidence(x)} for x in present],
            "conflicts": conflicts, "reasons": reasons,
        })

    buckets = {"medium": [], "low": []}
    for a, b, level, reasons in info["suggestions"]:
        if a in by_id and b in by_id:
            buckets.setdefault(level, []).append({
                "a": {"listing": by_id[a], "score": scores.get(a), "evidence": evidence(by_id[a])},
                "b": {"listing": by_id[b], "score": scores.get(b), "evidence": evidence(by_id[b])},
                "reasons": reasons,
            })
    return templates.TemplateResponse(request, "duplicates.html", _ctx(
        request, groups=groups, medium=buckets["medium"], low=buckets["low"],
        n_active=len(info["active"]),
    ))


@app.post("/duplicates/dismiss")
async def dup_dismiss(request: Request):
    form = await request.form()
    a, b = _int(form.get("a")), _int(form.get("b"))
    if a and b:
        services.dedup_action(repo(), "dismiss", pair=(a, b))
    return RedirectResponse(auth.safe_next(form.get("next"), "/duplicates"), status_code=303)


@app.post("/duplicates/merge")
async def dup_merge(request: Request):
    form = await request.form()
    a, b = _int(form.get("a")), _int(form.get("b"))
    if a and b:
        services.dedup_action(repo(), "merge", pair=(a, b))
    return RedirectResponse(auth.safe_next(form.get("next"), "/duplicates"), status_code=303)


@app.post("/duplicates/split")
async def dup_split(request: Request):
    form = await request.form()
    members = [i for i in (_int(x) for x in form.getlist("member")) if i]
    if len(members) >= 2:
        services.dedup_action(repo(), "split", members=members)
    return RedirectResponse(auth.safe_next(form.get("next"), "/duplicates"), status_code=303)


@app.post("/duplicates/confirm")
async def dup_confirm(request: Request):
    form = await request.form()
    members = [i for i in (_int(x) for x in form.getlist("member")) if i]
    if len(members) >= 2:
        services.dedup_action(repo(), "confirm", members=members, note="fold acknowledged")
    return RedirectResponse(auth.safe_next(form.get("next"), "/duplicates"), status_code=303)


# ---------------------------------------------------------------------------
# Map + commute (G5)
# ---------------------------------------------------------------------------
def _map_filters(price_min, price_max, beds_min, beds_max, area, q, no_fee,
                 verified_only, rent_stabilized_only, max_deposit, hood):
    # G7 T2: coerce here too, so /map + /api/map-data accept blank numeric fields
    # (str "") without a 422, exactly like the home list.
    price_min, price_max = _num(price_min), _num(price_max)
    beds_min, beds_max, max_deposit = _num(beds_min), _num(beds_max), _num(max_deposit)
    filters = {}
    if price_min is not None:
        filters["price_min"] = price_min
    if price_max is not None:
        filters["price_max"] = price_max
    if beds_min is not None:
        filters["beds_min"] = beds_min
    if beds_max is not None:
        filters["beds_max"] = beds_max
    if area and area.strip():
        filters["area"] = area.strip()
    if q and q.strip():
        filters["q"] = q.strip()
    if no_fee:
        filters["no_fee"] = True
    if verified_only:
        filters["verified_only"] = True
    if rent_stabilized_only:
        filters["rent_stabilized_only"] = True
    if max_deposit is not None:
        filters["max_deposit"] = max_deposit
    hoods = [h for h in hood if h and h.strip()]
    if hoods:
        filters["neighborhoods"] = hoods
    return filters


def _statuses_for(status):
    if status == "all":
        return None
    if status == "rejected":
        return ["rejected"]
    return ["active", "liked", "saved", "undecided"]


@app.get("/map", response_class=HTMLResponse)
def map_page(request: Request, status: str = "shortlist",
             price_min: str = "", price_max: str = "",
             beds_min: str = "", beds_max: str = "",
             area: str = "", q: str = "", no_fee: bool = False,
             verified_only: bool = False, rent_stabilized_only: bool = False,
             max_deposit: str = "", hood: list[str] = Query(default=[])):
    r = repo()
    settings = r.get_settings()
    filters = _map_filters(price_min, price_max, beds_min, beds_max, area, q, no_fee,
                           verified_only, rent_stabilized_only, max_deposit, hood)
    # G6.1 T1: commute mode is user-selectable (transit default). A ?mode= override wins
    # for a one-off view; otherwise the persisted commute_mode setting is used.
    mode = request.query_params.get("mode") or settings.get("commute_mode") or "transit"
    data = services.map_rows(r, statuses=_statuses_for(status), filters=filters or None, mode=mode)
    # G19 (Q7): Google's tiles load only when a browser key is set AND the online map is on —
    # the page gets the key only then (else it draws the offline SVG board), so the page and
    # this log always agree. I3 transparency floor for the browser tile channel: every page
    # that loads tiles logs one 'map session' (graft 10), with or without a commute anchor.
    tiles = services.map_tiles_on(settings)
    browser_key = get_secret("gmaps_browser_key", settings) if tiles else None
    if tiles:
        if data["anchor"]:
            services.log_tile_session(r, data["anchor"])
        else:
            services.log_tile_session(r, services.MAP_CENTER,
                                      where="at the default city centre (no commute anchor set)")
    audit = [{"summary": d.summary, "when": d.created_at}
             for d in r.list_decisions(limit=200) if d.event_type == "outbound_geo"][:8]
    return templates.TemplateResponse(request, "map.html", _ctx(
        request, pins=data["pins"], no_coords=data["no_coords"], anchor=data["anchor"],
        online_enabled=data["online_enabled"], browser_key=browser_key or "",
        anchor_text=settings.get("commute_anchor", ""), audit=audit, status=status,
        # G6.1 T1: the chosen mode, the available modes, and an HONEST one-line status
        # (is commute the live Google number, and if not, exactly why it fell back).
        mode=data["mode"], commute_modes=services.COMMUTE_MODES,
        commute_status=data["commute_status"],
        # G6.1 T2: the styled vector Map ID (a real one enables the Nest palette +
        # advanced markers; ships as the DEMO placeholder until the director sets one).
        map_id=settings.get("map_id") or "DEMO_MAP_ID",
        map_center=list(services.MAP_CENTER),     # G19: where the map opens without an anchor
        # G6 Places lens toggle: the SHARED filtered-set size (mapped + not-mapped),
        # so the count never overstates the map — map.html keeps its own on-map /
        # not-mapped disclosure.
        lens_count=len(data["pins"]) + data["no_coords"],
    ))


@app.get("/api/map-data")
def api_map_data(request: Request, status: str = "shortlist",
                 price_min: str = "", price_max: str = "",
                 beds_min: str = "", beds_max: str = "",
                 area: str = "", q: str = "", no_fee: bool = False,
                 verified_only: bool = False, rent_stabilized_only: bool = False,
                 max_deposit: str = "", hood: list[str] = Query(default=[])):
    r = repo()
    filters = _map_filters(price_min, price_max, beds_min, beds_max, area, q, no_fee,
                           verified_only, rent_stabilized_only, max_deposit, hood)
    mode = request.query_params.get("mode") or r.get_settings().get("commute_mode") or "transit"
    return JSONResponse(services.map_rows(r, statuses=_statuses_for(status), filters=filters or None, mode=mode))


@app.post("/map/anchor")
async def map_anchor(request: Request):
    form = await request.form()
    r = repo()
    lat, lng = _num(form.get("lat")), _num(form.get("lng"))
    from ..models import DecisionLog
    if lat is not None and lng is not None:                 # pin-drop — ZERO network
        r.set_setting("commute_anchor_lat", lat)
        r.set_setting("commute_anchor_lng", lng)
        r.log_decision(DecisionLog(event_type="preference_edit",
                                   summary=f"Commute anchor set by pin-drop ({lat:.5f}, {lng:.5f}) — no network.",
                                   payload={"lat": lat, "lng": lng}))
    else:                                                    # geocode the address (online, logged)
        address = (form.get("address") or "").strip()
        if address:
            r.set_setting("commute_anchor", address)
            from ..sources import routing
            coord = routing.get_provider(r.get_settings()).geocode(r, address)
            if coord:
                r.set_setting("commute_anchor_lat", coord[0])
                r.set_setting("commute_anchor_lng", coord[1])
    return RedirectResponse(auth.safe_next(form.get("next"), "/map"), status_code=303)


@app.post("/map/toggle")
async def map_toggle(request: Request):
    form = await request.form()
    r = repo()
    r.set_setting("map_online_enabled", "on" in form or form.get("map_online_enabled") == "1")
    return RedirectResponse(auth.safe_next(form.get("next"), "/map"), status_code=303)


@app.post("/map/mode")
async def map_mode(request: Request):
    """G6.1 T1: persist the chosen commute mode (transit default). The commute_cache is
    already keyed by mode, so switching just fills a different cache slot."""
    form = await request.form()
    mode = (form.get("mode") or "transit").strip()
    if mode in services.COMMUTE_MODES:
        repo().set_setting("commute_mode", mode)
    return RedirectResponse(auth.safe_next(form.get("next"), "/map"), status_code=303)


# ---------------------------------------------------------------------------
# Listing detail + feedback
# ---------------------------------------------------------------------------
def _rent_history(observations) -> list:
    """G16: the distinct rents a listing was seen at, newest first —
    ``[{rent, date, kind}]``, one entry per change (a capture repeating the rent before it
    adds nothing). Built from the append-only observation rows; nothing is inferred."""
    out = []
    # ``observations`` arrive newest first (time, then row id): reversed is oldest first,
    # with captures inside one second kept in the order they were written.
    for o in reversed(list(observations)):
        rent = o.get("rent")
        if not rent or rent <= 0:
            continue
        if out and abs(out[-1]["rent"] - rent) < 0.5:
            continue
        out.append({"rent": rent, "date": (o.get("captured_at") or "")[:10], "kind": o.get("page_kind")})
    return list(reversed(out))


# G18 (§3.12): what the correction route says back on the listing page (?fx=...).
_FACT_TOASTS = {
    "saved": "Saved — set by hand. No capture or description reading will change it; Undo puts it back.",
    "undone": "Undone — the earlier value and its source are back.",
    # the earlier value was put back, then the description / photos as they are NOW moved it (G20)
    "undone-moved": ("Undone — the hand-set value is gone. The field follows its sources again, and what they "
                     "say now differs from the earlier value: see the field below."),
    "moved": "this value changed since; nothing was undone",
    "stale": "The reading changed since this page was loaded, so nothing was saved. Look again and retry.",
    "bad": "Nothing was saved — that choice does not fit this fact.",
}

# G19 (§3.1, Q13): the listing page's two views. Simple is the default for everyone; ``?view=``
# picks one (and the page remembers it). Every section is rendered either way; CSS hides by view.
DETAIL_VIEWS = ("simple", "full")

# G19 (§3.3): what the review route says back (?rv=<where>-<outcome>). ``where`` places the toast:
# 'vision' in "What each photo shows", 'reading' beside the readings not used.
REVIEW_KINDS = ("vision_photo", "vision_note", "reading")
_REVIEW_WHERE = ("vision", "reading")
_REVIEW_TOASTS = {
    "approved": "Approved — recorded. It changes no value, score or ranking.",
    "rejected": "Rejected — recorded. The reading stays here, greyed; it changes no value, score or ranking.",
    "cleared": "Undone — your verdict is cleared. Both records stay in Memory.",
    "stale": "This reading changed since the page was loaded, so nothing was saved. Look again and retry.",
    "gone": "Nothing was saved — that reading is not one of this listing's.",
    "bad": "Nothing was saved — that verdict does not fit this reading.",
}
_REVIEW_PAST = {"approve": "approved", "reject": "rejected", "clear": "cleared"}


def _review_toast(rv: str) -> tuple:
    """(where, key, copy) for ``?rv=``, or ("", "", None) for anything else."""
    where, _, key = (rv or "").partition("-")
    if where in _REVIEW_WHERE and key in _REVIEW_TOASTS:
        return where, key, _REVIEW_TOASTS[key]
    return "", "", None


# G20 (§3.7, D20): what the photo-answer route says back on the listing page (?pa=...). Approving a
# photo answer IS setting the field by hand (G18's Approve), so it reaches the score — and says so.
PHOTO_ANSWER_VERDICTS = ("approve", "reject", "unreject", "undo")
_PA_TOASTS = {
    "approved": "Approved — set by hand from the photos' answer. It counts in the score now; Undo removes "
                "the hand-set value.",
    "rejected": "Rejected — this answer is not used; any value it had filled was taken back.",
    # Undoing a rejection re-applies the answer under the same rules; what that gives is read from the
    # field's photo status afterwards — "used" only when the answer really fills the field (G20 review).
    "unrejected": "Rejection undone — the photos' answer is considered again; its row shows where it stands.",
    "unrejected-used": "Rejection undone — the photos' answer is used again.",
    "unrejected-held": "Rejection undone — the photos' answer is back to waiting for your approval; it is "
                       "not used until you approve it.",
    "unrejected-disputed": "Rejection undone — the photos' answer is considered again; it disagrees with the "
                           "description, so the field is left unknown until you settle it.",
    "unrejected-kept": "Rejection undone — the photos' answer is considered again; another source is kept, so "
                       "it is not used.",
    "undone": ("Undone — the hand-set value is gone; the field follows the description and the photos "
               "again under the usual rules."),
    "moved": "this value changed since; nothing was undone",
    "stale": "The photos' answer changed since this page was loaded, so nothing was saved. Look again and retry.",
    "bad": "Nothing was saved — that action does not apply to this answer now. Reload the page to see where it stands.",
}
_PA_PAST = {"approve": "approved", "reject": "rejected", "unreject": "unrejected", "undo": "undone"}
# The photo status an undone rejection lands on -> its toast (anything else: the neutral one).
_PA_UNREJECTED = {"filled": "unrejected-used", "corroborated": "unrejected-used", "held": "unrejected-held",
                  "disputed": "unrejected-disputed", "kept": "unrejected-kept"}


@app.get("/listings/{listing_id}", response_class=HTMLResponse)
def listing_detail(request: Request, listing_id: int, fb: str = "", fx: str = "", view: str = "",
                   rv: str = "", pa: str = ""):
    r = repo()
    listing = r.get_listing(listing_id)
    if listing is None:
        # G17: ids are unique across datasets, so a link from another dataset lands here.
        return templates.TemplateResponse(request, "missing.html", _ctx(
            request, listing_id=listing_id, dataset_label=databases.current_label()), status_code=404)
    score = r.latest_score(listing_id)
    from ..vision import present as _present
    from ..vision import verdicts as _verdicts
    from ..sources import llm as _llm
    from . import chips as _chips
    from . import facts_view as _facts
    from . import reviews as _reviews
    settings = r.get_settings()
    llm_ready = _llm.get_provider(settings).available(settings)   # G18: is there an LLM key here?
    conn = r._conn()
    try:
        vision = _present.listing_view(conn, listing)   # G14: read-side vision; None when absent
        # G19 (§3.3, Q14): this page's copy carries the reviewer's verdicts; a rejected photo reading
        # leaves the coverage summary HERE only (Top Picks / welcome / cards never see a verdict)
        vision = _verdicts.apply_verdicts(conn, listing, vision)
        photos = _photos_for(r, listing)                # gen9.1: full gallery (local-first)
        if _present._profile(listing) is not None:      # G15: interior-first display order (order only)
            photos = _present.interior_first(photos, _present.room_by_media(conn, listing.id))
        facts = _facts.panel(conn, listing, llm_ready)  # G18: "What we read in the description"
        facts = _reviews.annotate(conn, listing, facts)  # G19 (Q4): a verdict on each reading not used
    finally:
        conn.close()
    review_where, review_key, review_toast = _review_toast(rv)
    from . import photo_answers_view as _pav
    pa_empty = _pav.EMPTY
    try:                                                # G20 (§3.7): "What the photos answer" ($0, attributes only)
        photo_answers = _pav.panel(listing, photos)
    except Exception:                                   # a malformed record: the page still renders (S3)
        import logging
        logging.getLogger("nest").exception("G20: the photo record of listing %s could not be shown", listing_id)
        photo_answers, pa_empty = None, _pav.UNREADABLE
    chips = _chips.chip_states(listing)                 # G15: the four tri-state chips (display-only)
    prefs = {p.key: p for p in r.list_preferences()}
    return templates.TemplateResponse(request, "listing_detail.html", _ctx(
        request, listing=listing, score=score,
        photos=photos,
        vision=vision,                             # G14: coverage hero + per-photo reads + marker
        photo_hint=_verdicts.simple_hint(vision),  # G19 (Q20): Simple's one line about photo notes
        chips=chips, chip_order=_chips.CHIP_ORDER, gap_count=_chips.gap_count(chips),   # G15
        facts=facts, unknown_hints=_facts.unknown_hints(listing, score, prefs, facts),  # G18
        fact_toast=_FACT_TOASTS.get(fx), fact_toast_key=fx if fx in _FACT_TOASTS else "",
        review_toast=review_toast, review_key=review_key, review_where=review_where,   # G19 (§3.3)
        photo_answers=photo_answers, pa_empty=pa_empty,                               # G20 (§3.7)
        pa_toast=_PA_TOASTS.get(pa), pa_toast_key=pa if pa in _PA_TOASTS else "",
        groups=_breakdown_by_tier(score),
        # G16: how the listing changed over its captures (newest-wins history + kept conflicts)
        rent_history=_rent_history(r.list_observations([listing_id]).get(listing_id, [])),
        fact_conflicts=[c for c in ((listing.attributes or {}).get("conflicts") or [])
                        if isinstance(c, dict)],
        feedback_history=r.list_feedback(listing_id),
        reject_reason=r.latest_reject_reason(listing_id),
        fb=fb,
        view=view if view in DETAIL_VIEWS else DETAIL_VIEWS[0],   # G19: the initial view
        fee_tags=_chips.fee_tags(listing, score),                 # G19 (Q11): a fee's quiet source tag
        geo=services.detail_map(settings, listing),               # G19 (§3.2): "Where it is" (no log here)
    ))


@app.post("/listings/{listing_id}/map-session")
async def listing_map_session(listing_id: int, request: Request):
    """G19 (§3.2, Q6): the listing page's beacon, sent once just before it injects Google's Maps
    script — so ``outbound_geo`` records a tile session only when the tiles really load (I3), never
    on a mere page render. PUBLIC like the page; this handler refuses another site's POST itself,
    and the G17 middleware checks the page's dataset stamp. It writes ONE ``outbound_geo`` record
    and nothing else (no rescore) — and only when ``detail_map`` says the map may load; the page
    loads the tiles only after an ``ok`` answer, so a refused beacon means no tiles."""
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    r = repo()
    listing = r.get_listing(listing_id)
    if listing is None:
        return JSONResponse({"ok": False, "error": "no such listing"}, status_code=404)
    geo = services.detail_map(r.get_settings(), listing)
    if geo["state"] != "map":
        return JSONResponse({"ok": False, "state": geo["state"],
                             "error": "the online map is not available for this listing"}, status_code=400)
    services.log_tile_session(r, geo["coords"], listing_id=listing_id,
                              where=f"on listing {listing_id}'s location")
    return JSONResponse({"ok": True, "state": geo["state"]})


def _review_back(listing_id: int, where: str, key: str, anchor: str) -> RedirectResponse:
    """Back to the item, inside a Full-only block, so the reviewer stays in Full (§3.1)."""
    return RedirectResponse(f"/listings/{listing_id}?rv={where}-{key}#{anchor}", status_code=303)


@app.post("/listings/{listing_id}/review")
async def review_listing_reading(listing_id: int, request: Request):
    """G19 (§3.3, Q1–Q4, Q14–Q16): Approve / Reject (or Undo: ``clear``) on one LLM reading of
    this listing — a photo reading (``kind=vision_photo``, ``mv`` = its media_vision row id), a
    photo note (``vision_note``, ``mv`` + ``note``) or a G18 reading not used (``reading``,
    ``target`` / ``by`` / ``quote`` / ``text_hash``). Each appends ONE ``decision_log`` event beside
    the reading and changes nothing else: no field, no attribute, no score row (never rescored).
    PUBLIC like the page (anyone who opens it may review, Q15); this handler refuses another site's
    POST itself, and the G17 middleware checks the page's dataset stamp. It never follows a posted
    ``next``: it goes back to the item's own anchor."""
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    r = repo()
    kind = (form.get("kind") or "").strip()
    if r.get_listing(listing_id) is None or kind not in REVIEW_KINDS:
        return RedirectResponse(f"/listings/{listing_id}", status_code=303)
    verdict = (form.get("verdict") or "").strip()
    from ..vision import verdicts as _verdicts
    from . import reviews as _reviews

    where, fallback = ("reading", "not-used") if kind == "reading" else ("vision", "vision-reads")
    conn = r._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if kind == "reading":
            out = _reviews.record_reading_verdict(
                conn, listing_id, form.get("target"), form.get("by"), form.get("quote"),
                form.get("text_hash"), verdict)
        else:
            out = _verdicts.record_verdict(
                conn, listing_id, (form.get("mv") or "").strip(),
                "photo" if kind == "vision_photo" else "note", form.get("note"), verdict)
        conn.commit()
    except (_verdicts.VerdictError, _reviews.ReviewError) as exc:
        conn.rollback()
        return _review_back(listing_id, where, exc.key, fallback)
    finally:
        conn.close()
    return _review_back(listing_id, where, _REVIEW_PAST[verdict], out["anchor"])


@app.post("/listings/{listing_id}/feedback")
async def submit_feedback(listing_id: int, request: Request):
    form = await request.form()
    kind = (form.get("kind") or "").strip()
    reason = (form.get("reason") or "").strip()
    r = repo()
    # Guard against a malformed kind or a stale listing id — redirect gracefully
    # rather than 500 (consistent with the detail route).
    if kind not in FEEDBACK_KINDS or r.get_listing(listing_id) is None:
        return RedirectResponse(f"/listings/{listing_id}", status_code=303)
    apply_feedback(r, listing_id, kind, reason)
    return RedirectResponse(f"/listings/{listing_id}?fb=ok", status_code=303)


def _facts_back(listing_id: int, key: str) -> RedirectResponse:
    return RedirectResponse(f"/listings/{listing_id}?fx={key}#facts", status_code=303)


@app.post("/listings/{listing_id}/facts")
async def correct_listing_fact(listing_id: int, request: Request):
    """G18 §3.12 (D14): Alyssa corrects a value read from the description — Approve
    (``confirm``: the reading is right), Reject (``wrong``: a yes/no flips, a category / number
    takes the optional picked value, else becomes unknown) or Unknown; G19 (Q3) renamed the
    buttons only. PUBLIC like /reconsider (the Human's G15.3 access
    model), so this handler refuses a form posted by another site itself; the page's dataset
    stamp is checked by the G17 middleware. The hand-set value outranks every writer (I7);
    only this listing is rescored."""
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    r = repo()
    if r.get_listing(listing_id) is None:
        return RedirectResponse(f"/listings/{listing_id}", status_code=303)
    from .. import data_foundation as _df

    conn = r._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _df.correct_fact(conn, listing_id, (form.get("target") or "").strip(),
                         (form.get("verdict") or "").strip(), (form.get("value") or "").strip() or None,
                         seen=form.get("seen"))
        conn.commit()
    except _df.CorrectionError as exc:
        conn.rollback()
        return _facts_back(listing_id, "stale" if "changed since" in str(exc) else "bad")
    finally:
        conn.close()
    services.score_and_store(r, r.get_listing(listing_id), log=False)
    return _facts_back(listing_id, "saved")


@app.post("/listings/{listing_id}/facts/undo")
async def undo_listing_fact(listing_id: int, request: Request):
    """G18 §3.12: Undo a hand-set value — a compare-and-swap that restores the prior value AND
    its prior source, or refuses ("this value changed since; nothing was undone"). PUBLIC,
    same-origin checked here, dataset-stamped; rescores only this listing."""
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    r = repo()
    if r.get_listing(listing_id) is None:
        return RedirectResponse(f"/listings/{listing_id}", status_code=303)
    from .. import data_foundation as _df

    conn = r._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        out = _df.undo_fact_correction(conn, listing_id, (form.get("target") or "").strip(),
                                       (form.get("at") or "").strip())
        conn.commit()
    finally:
        conn.close()
    if not out["ok"]:
        return _facts_back(listing_id, "moved")
    services.score_and_store(r, r.get_listing(listing_id), log=False)
    return _facts_back(listing_id, "undone-moved" if out.get("moved") else "undone")


def _photo_answers_back(listing_id: int, key: str, target: str = "") -> RedirectResponse:
    """Back to the field's row (on success) or the panel (on a refusal) — both in Full."""
    anchor = f"pa-{target}" if target else "photo-answers"
    return RedirectResponse(f"/listings/{listing_id}?pa={key}#{anchor}", status_code=303)


@app.post("/listings/{listing_id}/photo-answers")
async def photo_answer_verdict(listing_id: int, request: Request):
    """G20 (§3.7, D20): a person's verdict on what the photos answer about one field — ``approve``
    (= setting the field by hand to the photos' answer, exactly G18's Approve: a ``from: 'human'``
    value that counts in the score), ``reject`` (the answer is not used; a value it filled is taken
    back), ``unreject`` (``at`` = the rejection's time) or ``undo`` (G18's Undo of the hand-set value,
    ``at`` = its time; a compare-and-swap). ``seen`` = the answer's ``reading_token`` the page showed:
    an answer that changed since is refused. One BEGIN IMMEDIATE transaction; on success only this
    listing is rescored. PUBLIC like /facts (the Human's G15.3 access model), so this handler refuses
    a form posted by another site itself; the G17 middleware checks the page's dataset stamp. It
    never follows a posted ``next``."""
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    r = repo()
    if r.get_listing(listing_id) is None:
        return RedirectResponse(f"/listings/{listing_id}", status_code=303)
    from .. import data_foundation as _df
    from ..enrichment import photo_evidence as _pe

    target = (form.get("target") or "").strip()
    verdict = (form.get("verdict") or "").strip()
    if target not in _pe.FIELDS or verdict not in PHOTO_ANSWER_VERDICTS:
        return _photo_answers_back(listing_id, "bad")
    seen = form.get("seen")
    at = (form.get("at") or "").strip()
    conn = r._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if verdict == "approve":
            out = _df.confirm_photo_answer(conn, listing_id, target, seen=seen)
        elif verdict == "reject":
            out = _df.reject_photo_answer(conn, listing_id, target, seen=seen)
        elif verdict == "unreject":
            out = _df.unreject_photo_answer(conn, listing_id, target, at)
        else:
            out = _df.undo_fact_correction(conn, listing_id, target, at)
        if out.get("ok") is False:            # a compare-and-swap that found the value moved
            conn.rollback()
            return _photo_answers_back(listing_id, "moved")
        conn.commit()
    except _df.CorrectionError as exc:
        conn.rollback()
        return _photo_answers_back(listing_id, "stale" if "changed since" in str(exc) else "bad")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    listing = r.get_listing(listing_id)
    services.score_and_store(r, listing, log=False)
    key = _PA_PAST[verdict]
    if verdict == "unreject":                 # say what the re-applied answer does now, never more
        st = out.get("status") if isinstance(out, dict) else None
        if st is None and listing is not None:
            st = _pe.status(listing.attributes or {}).get(target)
        key = _PA_UNREJECTED.get(st, key)
    return _photo_answers_back(listing_id, key, target)


@app.post("/listings/{listing_id}/reconsider")
def reconsider(listing_id: int):
    r = repo()
    from ..models import DecisionLog

    r.set_listing_status(listing_id, "active")
    r.log_decision(DecisionLog(
        event_type="feedback", summary=f"Reconsidering listing {listing_id} (back to active).",
        listing_id=listing_id, payload={"kind": "reconsider"},
    ))
    services.rescore_all(r, reason="reconsider")
    return RedirectResponse(f"/listings/{listing_id}", status_code=303)


# ---------------------------------------------------------------------------
# Intake (manual + paste)
# ---------------------------------------------------------------------------
@app.get("/intake", response_class=HTMLResponse)
def intake(request: Request):
    endpoint = _capture_endpoint()
    bm = _viewer_bookmarklet(request, endpoint)          # G15.3: the same builder + endpoint as /capture
    return templates.TemplateResponse(request, "intake.html", _ctx(
        request, listing=Listing(), sources=available_sources(),
        laundry_options=LAUNDRY_OPTIONS, walkup_options=WALKUP_OPTIONS,
        tristate_options=TRISTATE_OPTIONS,
        bookmarklet=bm["href"], bookmarklet_has_token=bm["carries_token"], capture_endpoint=endpoint,
    ), headers=_NO_STORE if bm["carries_token"] else None)


@app.post("/intake/paste", response_class=HTMLResponse)
async def intake_paste(request: Request):
    form = await request.form()
    fields = get_source("paste").build({"text": form.get("text", "")})
    prefilled = Listing(**fields)
    return templates.TemplateResponse(request, "_listing_form.html", _ctx(
        request, listing=prefilled,
        laundry_options=LAUNDRY_OPTIONS, walkup_options=WALKUP_OPTIONS,
        tristate_options=TRISTATE_OPTIONS, parsed=True,
    ))


@app.post("/intake")
async def intake_create(request: Request):
    form = await request.form()
    fields = get_source("manual").build(dict(form))
    listing = Listing(**fields)
    r = repo()
    listing.id = r.add_listing(listing)
    from ..models import DecisionLog

    r.log_decision(DecisionLog(
        event_type="intake", summary=f"Added '{listing.title or listing.address}' via {listing.source}.",
        listing_id=listing.id, payload={"source": listing.source, "rent": listing.rent},
    ))
    services.score_and_store(r, listing)
    return RedirectResponse(f"/listings/{listing.id}", status_code=303)


@app.get("/capture", response_class=HTMLResponse)
def capture_landing(request: Request):
    """The 'Capture' hub of the Add group: the one-click bookmarklet, the browser
    extension, and Save-As import gathered in one place, with a link to add a place by
    hand. G6.1 T3: the bookmarklet targets the configured endpoint (default the Railway
    hub, switchable to local) so it works from any device. G15.3: with access control on,
    only a logged-in viewer gets the (token-carrying) bookmarklet and the endpoint form."""
    endpoint = _capture_endpoint()
    bm = _viewer_bookmarklet(request, endpoint)
    return templates.TemplateResponse(request, "capture.html", _ctx(
        request, bookmarklet=bm["href"], bookmarklet_has_token=bm["carries_token"],
        capture_endpoint=endpoint, default_local=DEFAULT_CAPTURE_ENDPOINT,
        endpoint_is_local=_endpoint_is_local(endpoint),
    ), headers=_NO_STORE if bm["carries_token"] else None)


@app.post("/capture/endpoint")
async def set_capture_endpoint(request: Request):
    form = await request.form()
    ep = (form.get("capture_endpoint") or "").strip()
    if ep:
        repo().set_setting("capture_endpoint", ep)
    return RedirectResponse("/capture", status_code=303)


@app.post("/capture")
async def capture(request: Request):
    """Receive a StreetEasy page the user loaded in their OWN browser (via the
    extension, the bookmarklet, or the Save-As import), parse it with se_parser,
    and turn it into Nest listings: a search page adds many unverified stubs, a
    detail page enriches the matching stub with its real fees. Nothing is fetched
    or invented (I2/I3). Returns JSON {ok, added, enriched, total, parsed}."""
    # G6.1 T3 guards: a generous per-IP rate limit + a shape check, both bounding abuse.
    # G15.3 (the Human's 2026-09-29 decision): the endpoint is no longer open on a deploy —
    # when NEST_ACCESS_TOKEN is set, the access_gate middleware has already required the
    # token (X-Nest-Token / Bearer / the session cookie) before this runs.
    ip = request.client.host if request.client else "?"
    if not _rate_ok(ip):
        return _apply_capture_cors(
            JSONResponse({"ok": False, "error": "rate limited — try again shortly"}, status_code=429), request)
    ctype = request.headers.get("content-type") or ""
    if "application/json" in ctype:
        try:
            data = await request.json()
        except Exception:
            data = {}
    else:
        data = dict(await request.form())
    if not isinstance(data, dict):
        data = {}
    url, error = _capture_url(data)
    if error:
        return _apply_capture_cors(JSONResponse({"ok": False, "error": error}, status_code=400), request)
    result = services.ingest_capture(
        repo(), url, data.get("title", ""),
        data.get("kind", "auto"), data.get("html", ""),
    )
    resp = JSONResponse({
        "ok": True, "added": result["added"], "enriched": result["enriched"],
        "total": result["total"], "parsed": result["parsed"],
        "database": databases.current_label(),          # G17: which dataset it went into (R3)
    })
    warning = databases.problem()
    if warning:                                          # G17 review: never land unseen (I2)
        resp = JSONResponse({**json.loads(resp.body), "database_warning": warning})
    return _apply_capture_cors(resp, request)


@app.options("/capture")
async def capture_preflight(request: Request):
    # A CORS preflight never carries credentials, so it stays open (auth.ROUTE_POLICY).
    return _apply_capture_cors(Response(status_code=204), request, preflight=True)


# ---------------------------------------------------------------------------
# G15.3 — log in / log out with the shared access token (maker tools only).
# ---------------------------------------------------------------------------
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next_: str = Query("/", alias="next")):
    return templates.TemplateResponse(request, "login.html", _login_ctx(request, auth.safe_next(next_), None))


def _login_ctx(request: Request, nxt: str, error):
    """The log-in page keeps the nav group of where it will return to (a locked Develop tab
    lands here, and the Develop row should stay lit), not the default 'places'."""
    return _ctx(request, next=nxt, error=error, active_group=_active_group(nxt.split("?", 1)[0]))


@app.post("/login")
async def login_submit(request: Request):
    """Verify the token (constant-time) and set the session cookie: HMAC(token, a fixed
    message), never the token itself; HttpOnly, SameSite=Lax, Secure over https (Railway's
    proxy says so via X-Forwarded-Proto). WRONG tokens are rate-limited per client address
    (the right one is checked first and never refused, so a shared proxy address cannot be
    used to lock the maker out); a wrong token re-renders the page with a plain error. Only a
    same-site ``next`` is ever followed."""
    form = await request.form()
    nxt = auth.safe_next(form.get("next"))
    token = auth.access_token()
    if token is None:                                    # access control is off — nothing to log in to
        return RedirectResponse(nxt, status_code=303)
    if not auth.token_matches(str(form.get("token") or "")):
        if not auth.LOGIN_LIMIT.hit(auth.client_key(request)):
            return templates.TemplateResponse(request, "login.html", _login_ctx(
                request, nxt, "Too many attempts — wait a minute, then try again."), status_code=429)
        return templates.TemplateResponse(request, "login.html", _login_ctx(
            request, nxt, "That access token isn't right."), status_code=401)
    resp = RedirectResponse(nxt, status_code=303)
    resp.set_cookie(auth.COOKIE_NAME, auth.session_value(token), max_age=auth.SESSION_MAX_AGE,
                    path="/", httponly=True, samesite="lax", secure=auth.is_https(request))
    return resp


@app.post("/logout")
async def logout(request: Request):
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(auth.COOKIE_NAME, path="/", httponly=True, samesite="lax",
                       secure=auth.is_https(request))
    return resp


@app.get("/export")
def export_feed(since: int = 0, limit: int = 500):
    """G6.1 T3 sync feed: listings with id > ``since`` (the monotonic cursor), oldest
    first, capped at ``limit``. Only listing data is exported. G15.3 (the Human's
    2026-09-29 decision): a bulk export of every listing is a maker tool, so it needs the
    access token when one is set (a local instance pulls with NEST_HUB_TOKEN)."""
    r = repo()
    listings = r.list_listings_after(since, min(int(limit or 500), 1000))
    out = [services.export_listing(l) for l in listings]
    max_id = max((l.id for l in listings), default=int(since))
    # G17: name the dataset served, so a pulling instance notices when the hub switches.
    conn = r._conn()
    try:
        uid = databases.ensure_identity(conn)
        conn.commit()
    finally:
        conn.close()
    return JSONResponse({"listings": out, "count": len(out), "max_id": max_id, "since": int(since),
                         "dataset": {"uid": uid, "label": databases.current_label()}})


@app.get("/import", response_class=HTMLResponse)
def import_saved_page(request: Request):
    return templates.TemplateResponse(request, "import.html", _ctx(request))


# ---------------------------------------------------------------------------
# Harvest: a StreetEasy search, then each matching listing page, opened in the maker's own
# Chrome a click-started batch at a time (DATA_COLLECTION_NORTH_STAR §6) by the link-opener
# script, which this server starts locally. Maker tool: every /harvest route needs the token.
# ---------------------------------------------------------------------------
@app.get("/harvest", response_class=HTMLResponse)
def harvest_page(request: Request):
    return templates.TemplateResponse(request, "harvest.html", _ctx(request, **harvest.page_context()),
                                      headers=_NO_STORE)


@app.get("/harvest/preview")
def harvest_preview(request: Request):
    """The StreetEasy search URL(s) and the command a request would run — for the live preview."""
    settings, errors = harvest.settings_from(request.query_params)
    return JSONResponse({"urls": [] if errors else harvest.search_urls(settings),
                         "command": "" if errors else harvest.command_text(settings),
                         "errors": errors}, headers=_NO_STORE)


@app.post("/harvest/start")
async def harvest_start(request: Request):
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "refused: the request came from another site"}, status_code=403)
    settings, errors = harvest.settings_from(await request.form())
    if errors:
        return JSONResponse({"ok": False, "error": "; ".join(errors)}, status_code=400)
    ok, info = await run_in_threadpool(harvest.start, settings)
    if not ok:
        return JSONResponse({"ok": False, "error": info}, status_code=409)
    return JSONResponse({"ok": True, "run": info})


@app.post("/harvest/stop")
def harvest_stop(request: Request):
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "refused: the request came from another site"}, status_code=403)
    ok, info = harvest.stop()
    return JSONResponse({"ok": ok, ("run" if ok else "error"): info}, status_code=200 if ok else 409)


@app.get("/harvest/status")
def harvest_status(request: Request):
    return JSONResponse(harvest.status(), headers=_NO_STORE)


# ---------------------------------------------------------------------------
# Search / discovery (lawful sources, explicit per-use consent — I3)
# ---------------------------------------------------------------------------
@app.get("/search", response_class=HTMLResponse)
def search(request: Request):
    r = repo()
    settings = r.get_settings()
    return templates.TemplateResponse(request, "search.html", _ctx(
        request, providers=_provider_view(settings), settings=settings, criteria={}, result=None,
    ))


@app.post("/search", response_class=HTMLResponse)
async def run_search(request: Request):
    form = await request.form()
    provider_names = form.getlist("providers")
    criteria = {
        "price_min": _num(form.get("price_min")),
        "price_max": _num(form.get("price_max")),
        "beds_min": _num(form.get("beds_min")),
        "beds_max": _num(form.get("beds_max")),
        "area": (form.get("area") or "").strip(),
    }
    r = repo()
    active = {k: v for k, v in criteria.items() if v not in (None, "")}
    result = services.discover_and_stage(r, provider_names, active)
    settings = r.get_settings()
    return templates.TemplateResponse(request, "search.html", _ctx(
        request, providers=_provider_view(settings), settings=settings,
        criteria=criteria, result=result,
    ))


@app.post("/search/keys")
async def search_keys(request: Request):
    form = await request.form()
    r = repo()
    for field, secret in (("rentcast_api_key", "secret_rentcast_api_key"),
                          ("brave_api_key", "secret_brave_api_key")):
        val = (form.get(field) or "").strip()
        if val:
            r.set_setting(secret, val)
    return RedirectResponse("/search", status_code=303)


# ---------------------------------------------------------------------------
# G17 — Datasets: several databases, ONE global active one (the Human's 2026-10-05 decisions)
# ---------------------------------------------------------------------------
def _dataset_actor(request: Request) -> str:
    """Who acted, for the decision log: the maker (valid token), a visitor (access control
    on, no token) or the local user (access control off)."""
    if not auth.auth_enabled():
        return "the local user"
    return "the maker" if auth.verify(request) else "a visitor"


# One-shot messages for the Datasets page, keyed by a random token in the redirect: a crafted
# or stale link shows nothing (the page never echoes free text from its URL).
_FLASH: dict = {}
_FLASH_MAX = 200


def _datasets_back(msg: str = "", err: str = "") -> RedirectResponse:
    token = secrets.token_urlsafe(9)
    _FLASH[token] = ("err", err[:400]) if err else ("msg", msg[:400])
    while len(_FLASH) > _FLASH_MAX:
        _FLASH.pop(next(iter(_FLASH)))
    return RedirectResponse("/preferences/databases?" + urlencode({"f": token}), status_code=303)


def _dataset_failure(exc: Exception) -> str:
    if isinstance(exc, databases.DatasetError):
        return str(exc)
    return f"the dataset action failed ({exc.__class__.__name__}: {str(exc)[:120]}); see the log"


@app.get("/preferences/databases", response_class=HTMLResponse)
def datasets_page(request: Request, f: str = ""):
    from ..enrichment import note_jobs
    from ..vision import jobs

    kind, text = _FLASH.pop(f, (None, None)) if f else (None, None)
    state = databases.listing()
    return templates.TemplateResponse(request, "databases.html", _ctx(
        request, state=state, defaults=databases.default_labels(),
        msg=text if kind == "msg" else "", err=text if kind == "err" else "",
        job_running=jobs.running(), job_dataset=jobs.dataset_label(),
        note_job=note_jobs.status(), note_counts=_note_counts()))


def _note_counts():
    """G18: the active dataset's description-reading state for the Datasets page (guarded: a
    count never breaks the page)."""
    from ..enrichment import note_jobs

    try:
        r = repo()
        conn = r._conn()
        try:
            return note_jobs.counts(conn, r.get_settings())
        finally:
            conn.close()
    except Exception:
        return None


@app.post("/preferences/databases/switch")
async def datasets_switch(request: Request):
    """Switch the ONE active database for everyone (R2). Open to Alyssa (R5); a form posted
    by another site is refused, like a maker-tool POST."""
    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    try:
        out = await run_in_threadpool(databases.switch_database, (form.get("id") or "").strip(),
                                      actor=_dataset_actor(request))
    except (databases.DatasetError, OSError, sqlite3.Error) as exc:
        return _datasets_back(err=_dataset_failure(exc))
    if out.get("noop"):
        return _datasets_back(msg=f"'{out['to']}' is already active.")
    return _datasets_back(msg=f"Now using '{out['to']}' (was '{out['from']}') — for everyone.")


@app.post("/preferences/databases/new")
async def datasets_new(request: Request):
    form = await request.form()
    make_active = bool(form.get("make_active"))
    try:
        e = await run_in_threadpool(databases.create_database, form.get("label"),
                                    actor=_dataset_actor(request), make_active=make_active,
                                    expect_active=(form.get("expect_active") or None))
    except (databases.DatasetError, OSError, sqlite3.Error) as exc:
        return _datasets_back(err=_dataset_failure(exc))
    return _datasets_back(msg=f"Created '{e['label']}' with a copy of the current preferences and settings"
                              + (" and switched to it — for everyone." if make_active else "."))


@app.post("/preferences/databases/rename")
async def datasets_rename(request: Request):
    form = await request.form()
    try:
        e = await run_in_threadpool(databases.rename_database, (form.get("id") or "").strip(),
                                    form.get("label"), actor=_dataset_actor(request))
    except (databases.DatasetError, OSError, sqlite3.Error) as exc:
        return _datasets_back(err=_dataset_failure(exc))
    return _datasets_back(msg=f"Renamed to '{e['label']}'.")


@app.post("/preferences/databases/archive")
async def datasets_archive(request: Request):
    form = await request.form()
    try:
        out = await run_in_threadpool(databases.archive_and_start_new, form.get("archive_label"),
                                      form.get("new_label"), actor=_dataset_actor(request),
                                      expect_active=(form.get("expect_active") or None))
    except (databases.DatasetError, OSError, sqlite3.Error) as exc:
        return _datasets_back(err=_dataset_failure(exc))
    return _datasets_back(msg=f"Archived '{out['was']}' as '{out['archived']}'; now using "
                              f"'{out['new']['label']}'. Edit the budget under Preferences.")


# ---------------------------------------------------------------------------
# Preferences + settings
# ---------------------------------------------------------------------------
@app.get("/preferences", response_class=HTMLResponse)
def preferences(request: Request):
    r = repo()
    prefs = r.list_preferences()
    by_tier = {t: [p for p in prefs if p.tier == t] for t in PREFERENCE_TIERS}
    return templates.TemplateResponse(request, "preferences.html", _ctx(
        request, by_tier=by_tier, settings=r.get_settings(), defaults=DEFAULT_SETTINGS,
    ))


@app.post("/preferences")
async def update_preferences(request: Request):
    form = await request.form()
    r = repo()
    old_limit = r.get_settings().get("walkup_floor_limit")
    limit_changed = False
    # Update weights + active flags for each preference.
    for pref in r.list_preferences():
        weight_raw = form.get(f"weight_{pref.id}")
        active = f"active_{pref.id}" in form
        weight = None
        if weight_raw not in (None, ""):
            try:
                weight = float(weight_raw)
            except ValueError:
                weight = None
        r.update_preference_fields(pref.id, weight=weight, active=active)
    # Update editable settings (numbers/bools/text).
    for key in ("budget_min", "budget_max", "income_annual", "sqft_min", "sqft_max", "walkup_floor_limit"):
        if form.get(key) not in (None, ""):
            try:
                value = float(form.get(key))
            except ValueError:
                continue
            if key == "walkup_floor_limit":
                try:
                    limit_changed = float(old_limit) != value
                except (TypeError, ValueError):
                    limit_changed = True
            r.set_setting(key, value)
    for key in ("commute_anchor", "living_setup", "unit_type", "target_area"):
        if form.get(key) is not None:
            r.set_setting(key, str(form.get(key)).strip())
    r.set_setting("has_guarantor", "has_guarantor" in form)

    from ..models import DecisionLog

    r.log_decision(DecisionLog(
        event_type="preference_edit", summary="Preferences / settings updated by hand.", payload={},
    ))
    if limit_changed:
        # G20 (D19): an elevator the photos saw waits for approval at or above this limit, so a new
        # limit re-applies every stored photo record ($0, no photo is read) before the rescore.
        from .. import data_foundation as _df

        conn = r._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _df.reapply_photo_records(conn, log=True)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    services.rescore_all(r, reason="preferences edited")
    return RedirectResponse("/preferences", status_code=303)


# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------
def _cmp_win(pairs, mode):
    """Winning indices among KNOWN cells only — but only when there is a REAL
    distinction: at least 2 known values AND not all equal (I2: a blank never wins or
    loses, an all-equal row highlights nothing). Ties mark every tied cell."""
    vals = [v for _, v in pairs]
    if len(vals) < 2 or len(set(vals)) < 2:
        return set()
    best = min(vals) if mode == "min" else max(vals)
    return {i for i, v in pairs if v == best}


_UPFRONT_PART_LABELS = {"rent": "first month's rent", "security_deposit": "deposit",
                        "application_fee": "application fee", "broker_fee": "broker fee",
                        "other_listed_fees": "other listed fees"}


def _upfront_view(listing, score) -> dict:
    """G15.3: a listing's move-in total for compare, with its completeness made explicit.

    ``total`` is the scorer's upfront_cost (the KNOWN components only; None/0 = unknown).
    ``complete`` is True only when the scorer says nothing is missing AND the rent itself is
    known (a total without the first month is partial too). A score stored before the scorer
    recorded completeness is re-derived from the listing (nyc_rules), never assumed complete.
    Returns {total, complete, missing, named, hint} (``named``: the missing parts in words).

    The ONE completeness rule for every place a move-in total is shown: compare, the list
    cards and the listing page reach it through the ``upfront_view`` template global."""
    m = (score.metrics or {}) if score else {}
    total = m.get("upfront_cost")
    if not total:
        return {"total": None, "complete": False, "missing": [], "named": [], "hint": ""}
    breakdown = m.get("upfront_breakdown") or {}
    complete = m.get("upfront_complete")
    missing = list(breakdown.get("unknown_components") or [])
    if complete is None:
        from ..domain.nyc_rules import upfront_cost
        derived = upfront_cost(listing)
        complete, missing = derived["complete"], list(derived["unknown_components"])
    if not (listing.rent and listing.rent > 0):
        complete = False
        missing.insert(0, "rent")
    complete = bool(complete)
    named = [] if complete else [_UPFRONT_PART_LABELS.get(k, k.replace("_", " ")) for k in missing]
    hint = ""
    if not complete:
        hint = ("Partial: " + (", ".join(named) if named else "some fees") + " unknown, so the real "
                "move-in may be higher than this. It can't win until those are known.")
    return {"total": total, "complete": complete, "missing": missing, "named": named, "hint": hint}


templates.env.globals["upfront_view"] = _upfront_view

from . import chips as _chips_for_templates  # noqa: E402  (G19, Q21: Simple's wording of a flag)
templates.env.globals["simple_flag"] = _chips_for_templates.simple_flag


def _cmp_cat_win(good_idxs, n):
    """Categorical winner (verified / no-fee / stabilized): the 'good' ones win, but
    only if there's a distinction (not all good, not all bad)."""
    return set(good_idxs) if 0 < len(good_idxs) < n else set()


def _compare_view(rows: list) -> dict:
    """Server-side compare table: known-only best-in-row, every unknown rendered as the
    shared 'unknown' token (never a silent 'no'), commute + honesty carried like the
    list/map. Each dim: {label, reason, cells:[{text, unknown, win}]}."""
    n = len(rows)
    L = [row["listing"] for row in rows]
    S = [row["score"] for row in rows]
    C = [row.get("commute") or {} for row in rows]

    def _m(v):
        try:
            return "$" + format(int(v), ",")
        except (TypeError, ValueError):
            return "—"

    def cell(text, unknown=False, win=False, partial=False, hint="", source=None, source_title=None,
             hedge=None):
        return {"text": text, "unknown": unknown, "win": win, "partial": partial, "hint": hint,
                "source": source, "source_title": source_title, "hedge": hedge}

    # G18 (§3.12): where a cell's value came from ("listing says", "set by hand", ...); a win
    # that rests only on the listing's own words is a HEDGED win (shown, never hidden).
    from ..domain.nyc_rules import rent_stab_text_label
    from ..enrichment import evidence as _evidence

    def src(i, *fields):
        short, full = _evidence.cell_source(L[i], fields)
        return {"source": short, "source_title": full}

    def hedged(i, *fields):
        return any(_evidence.text_held(L[i], f) for f in fields)

    dims = []

    fits = [(i, S[i].total) for i in range(n) if S[i] and not S[i].blocked]
    fw = _cmp_win(fits, "max")
    dims.append({"label": "Fit", "reason": "best fit", "cells": [
        cell(str(round(S[i].total)) if S[i] else "unknown", unknown=(S[i] is None), win=(i in fw)) for i in range(n)]})

    rents = [(i, L[i].rent) for i in range(n) if L[i].rent and L[i].rent > 0]
    rw = _cmp_win(rents, "min")
    dims.append({"label": "Rent / mo", "reason": "lowest rent", "cells": [
        cell(_m(L[i].rent) if (L[i].rent and L[i].rent > 0) else "unknown",
             unknown=not (L[i].rent and L[i].rent > 0), win=(i in rw)) for i in range(n)]})

    # G15.3 honesty: only a COMPLETE move-in total may win "lowest move-in". A partial total sums
    # only the KNOWN parts (an unknown deposit / fee is left out, not counted as $0), so it reads
    # falsely cheap — it is shown as "$X +?" with a hint naming what is missing, and never wins.
    U = [_upfront_view(L[i], S[i]) for i in range(n)]
    ups = [(i, U[i]["total"]) for i in range(n) if U[i]["total"] and U[i]["complete"]]
    uw = _cmp_win(ups, "min")
    dims.append({"label": "Move-in cost", "reason": "lowest move-in", "cells": [
        cell(_m(U[i]["total"]) if U[i]["total"] else "unknown", unknown=not U[i]["total"],
             win=(i in uw), partial=bool(U[i]["total"]) and not U[i]["complete"], hint=U[i]["hint"])
        for i in range(n)]})

    beds = [(i, L[i].bedrooms) for i in range(n) if not L[i].attributes.get("beds_unknown")]
    bw = _cmp_win(beds, "max")
    dims.append({"label": "Bedrooms", "reason": "most beds", "cells": [
        cell("unknown" if L[i].attributes.get("beds_unknown")
             else ("Studio" if L[i].bedrooms == 0 else str(int(L[i].bedrooms)) + " bd"),
             unknown=bool(L[i].attributes.get("beds_unknown")), win=(i in bw)) for i in range(n)]})

    coms = [(i, C[i].get("minutes")) for i in range(n) if C[i].get("minutes") is not None]
    cw = _cmp_win(coms, "min")
    dims.append({"label": "Commute", "reason": "shortest commute", "cells": [
        cell(C[i].get("label") if C[i].get("minutes") is not None else "unknown",
             unknown=(C[i].get("minutes") is None), win=(i in cw)) for i in range(n)]})

    # tri-state broker fee — "none" wins; None is UNKNOWN, never a silent "no".
    fee_w = _cmp_cat_win([j for j in range(n) if L[j].tenant_broker_fee == 0], n)
    dims.append({"label": "Broker fee", "reason": "no fee", "cells": [
        cell("unknown" if L[i].tenant_broker_fee is None
             else ("none" if L[i].tenant_broker_fee == 0 else _m(L[i].tenant_broker_fee)),
             unknown=(L[i].tenant_broker_fee is None),
             win=(i in fee_w),
             hedge=("listing says — verify" if i in fee_w and hedged(i, "tenant_broker_fee") else None),
             **src(i, "tenant_broker_fee")) for i in range(n)]})

    # tri-state rent-stabilized — None is UNKNOWN (fixes the old 'yes/no' that lied).
    rs_w = _cmp_cat_win([j for j in range(n) if L[j].is_rent_stabilized is True], n)
    dims.append({"label": "Rent-stabilized", "reason": "stabilized", "cells": [
        cell("unknown" if L[i].is_rent_stabilized is None else ("yes" if L[i].is_rent_stabilized else "no"),
             unknown=(L[i].is_rent_stabilized is None),
             win=(i in rs_w),
             hedge=(rent_stab_text_label(L[i]) if i in rs_w and hedged(i, "is_rent_stabilized") else None),
             **src(i, "is_rent_stabilized")) for i in range(n)]})

    for label, fn in (("Neighborhood", lambda i: L[i].neighborhood),
                      ("Subway", lambda i: L[i].nearest_subway)):
        dims.append({"label": label, "reason": "", "cells": [
            cell(fn(i) or "unknown", unknown=not fn(i)) for i in range(n)]})

    dims.append({"label": "Unit", "reason": "", "cells": [
        cell((L[i].unit_type or "—") + ((" · " + str(L[i].sqft) + " ft²") if L[i].sqft else ""),
             unknown=not L[i].unit_type) for i in range(n)]})
    dims.append({"label": "Laundry", "reason": "", "cells": [
        cell(L[i].laundry.replace("_", " ") if (L[i].laundry and L[i].laundry != "unknown") else "unknown",
             unknown=(not L[i].laundry or L[i].laundry == "unknown"), **src(i, "laundry")) for i in range(n)]})
    dims.append({"label": "Building", "reason": "", "cells": [
        cell((L[i].walkup_or_elevator or "—") + ((", fl " + str(L[i].floor)) if L[i].floor else ""),
             unknown=(not L[i].walkup_or_elevator or L[i].walkup_or_elevator == "unknown"),
             **src(i, "walkup_or_elevator", "floor")) for i in range(n)]})

    # honesty state — verified 'wins'; blocked/unverified stay clearly marked.
    def hon(i):
        if S[i] and S[i].blocked:
            return "blocked"
        if S[i] and any(f.get("code") == "fees_unverified" for f in S[i].flags):
            return "unverified"
        return "verified"
    hs = [hon(i) for i in range(n)]
    dims.append({"label": "Honesty", "reason": "verified", "cells": [
        cell(hs[i], unknown=False, win=(i in _cmp_cat_win([j for j in range(n) if hs[j] == "verified"], n)))
        for i in range(n)]})

    reds = [(i, len([f for f in (S[i].flags if S[i] else []) if f.get("level") == "red"])) for i in range(n)]
    known_reds = [(i, v) for i, v in reds if S[i] is not None]
    rw2 = _cmp_win(known_reds, "min")
    dims.append({"label": "Red flags", "reason": "fewest flags", "cells": [
        cell(str(v) if S[i] else "unknown", unknown=(S[i] is None), win=(i in rw2)) for i, (_, v) in enumerate(reds)]})

    # G18 (D13): "clear" only when every deal-breaker was actually checked. One we could not
    # verify (its data is missing) reads "unverified", and an unscored listing "unknown" (I2).
    def deal(i):
        if S[i] is None:
            return "unknown"
        if S[i].blocked:
            return "BLOCKED"
        if any(str(f.get("code", "")).startswith("dealbreaker_unknown_") for f in S[i].flags):
            return "unverified"
        return "clear"
    ds = [deal(i) for i in range(n)]
    dims.append({"label": "Deal-breaker", "reason": "", "cells": [
        cell(ds[i], unknown=ds[i] in ("unknown", "unverified")) for i in range(n)]})

    cols = [{"id": L[i].id, "title": L[i].title or L[i].address or ("listing " + str(L[i].id)),
             "blocked": bool(S[i] and S[i].blocked)} for i in range(n)]
    return {"cols": cols, "dims": dims}


@app.get("/compare", response_class=HTMLResponse)
def compare(request: Request, ids: list[str] = Query(default=[])):
    # The listings form submits repeated ?ids=1&ids=2&ids=3; also accept a single
    # comma-separated value so hand-built /compare?ids=1,2 links keep working.
    r = repo()
    id_list = []
    for chunk in ids:
        for x in str(chunk).split(","):
            if x.strip().isdigit() and int(x) not in id_list:
                id_list.append(int(x))
    rows = []
    for lid in id_list:
        listing = r.get_listing(lid)
        if listing:
            rows.append({"listing": listing, "score": r.latest_score(lid)})
    view = {"cols": [], "dims": []}
    if rows:
        # G7 T5: commute in compare — director chose LIVE routing, so reuse
        # commute_for_rows (cache -> online Google [logged, I3] -> subway estimate),
        # which respects the online toggle and degrades honestly.
        settings = r.get_settings()
        mode = settings.get("commute_mode") or "transit"
        services.commute_for_rows(r, rows, settings, mode)
        view = _compare_view(rows)
        for col in view["cols"]:
            others = [x for x in id_list if x != col["id"]]
            col["remove_url"] = ("/compare?" + urlencode([("ids", str(x)) for x in others])) if others else "/"
    return templates.TemplateResponse(request, "compare.html", _ctx(
        request, cols=view["cols"], dims=view["dims"], have=bool(rows)))


# ---------------------------------------------------------------------------
# Alyssa -> maker feedback channel (G6). The Suggestion path is fully isolated from
# the listing-feedback loop: it never touches feedback_events, scoring or preferences.
# ---------------------------------------------------------------------------
@app.get("/suggestions/new", response_class=HTMLResponse)
def suggestion_new(request: Request, from_: str = Query("/", alias="from"),
                   listing_id: Optional[int] = None):
    """The 'Tell the maker' MIXED form (G7): a quick mood/rating + category tags + an
    optional long-form note. HTMX loads it into the modal; a no-JS click renders the
    same partial wrapped as a full page, so it never breaks or loses context."""
    ctx = _ctx(request, from_path=from_ or "/", listing_id=listing_id, error=None,
               sug_tags=SUGGESTION_TAGS)
    if request.headers.get("hx-request") == "true":
        return templates.TemplateResponse(request, "_suggestion_form.html", ctx)
    return templates.TemplateResponse(request, "suggestion_page.html", ctx)


@app.post("/suggestions", response_class=HTMLResponse)
async def suggestion_create(request: Request):
    form = await request.form()
    body = (form.get("body") or "").strip()
    from_path = (form.get("from_path") or "/").strip() or "/"
    lid = _int(form.get("listing_id"))
    rating = _int(form.get("rating"))
    mood = (form.get("mood") or "").strip() or None
    tags = [t for t in form.getlist("tags") if t in SUGGESTION_TAGS]
    hx = request.headers.get("hx-request") == "true"
    # G7 mixed form: accept if ANY signal is present (she can send JUST a rating).
    if not (rating or mood or tags or body):
        ctx = _ctx(request, from_path=from_path, listing_id=lid, sug_tags=SUGGESTION_TAGS,
                   error="Add a rating, a tag, or a note before sending.")
        tmpl = "_suggestion_form.html" if hx else "suggestion_page.html"
        return templates.TemplateResponse(request, tmpl, ctx)
    # G17: the note names the dataset of the PAGE it was written on (and where it was filed,
    # when that differs), so '#<listing id>' always points at the right dataset.
    page_ds = request.query_params.get("_ds") or request.headers.get("x-nest-dataset") or ""
    page_label = databases.label_for_id(page_ds) if page_ds else None
    context = {"route": from_path, "dataset": page_label or databases.current_label()}
    if page_label and page_ds != databases.current_id():
        context["dataset_id"] = page_ds
        context["filed_in"] = databases.current_label()
    if lid:
        context["listing_id"] = lid
    payload = {}
    if rating is not None:
        payload["rating"] = rating
    if mood:
        payload["mood"] = mood
    if tags:
        payload["tags"] = tags
    # Stores FIRST, logs, then best-effort emails the maker (dormant by default).
    result = suggestions.submit_suggestion(repo(), body, kind="mixed", payload=payload, context=context)
    ctx = _ctx(request, sent=result["suggestion"])
    tmpl = "_suggestion_sent.html" if hx else "suggestion_sent_page.html"
    return templates.TemplateResponse(request, tmpl, ctx)


@app.get("/develop/inbox", response_class=HTMLResponse)
def inbox(request: Request, show: str = "open", tag: str = ""):
    """The maker's inbox (under Develop — the system's self-observation area). G7: rating/
    mood/tags/context at a glance, filter by tag or status, and mark shipped (the 'you
    asked -> done' loop). G15.3: a maker tool, so it needs the access token when one is set;
    Alyssa still sees the loop close through the 'it's live now' ribbon on her list page,
    whose 'got it' (POST /develop/inbox/{sid}/ack) stays open to her."""
    r = repo()
    if show == "archived":
        items = r.list_suggestions("archived")
    elif show == "all":
        items = r.list_suggestions()
    else:                                            # "open" = everything not archived
        items = [s for s in r.list_suggestions() if s.status != "archived"]
    if tag:
        items = [s for s in items if tag in (s.payload or {}).get("tags", [])]
    settings = r.get_settings()
    mailer = suggestions.MakerMailer(settings)
    return templates.TemplateResponse(request, "inbox.html", _ctx(
        request, items=items, show=show, tag=tag, all_tags=SUGGESTION_TAGS,
        maker_email=settings.get("maker_email", ""),
        email_live=mailer.available(settings),       # honest: is email delivery live or dormant?
        counts={"new": r.count_suggestions("new"), "all": r.count_suggestions()},
    ))


@app.post("/develop/inbox/{sid}/status")
async def inbox_status(sid: int, request: Request):
    from ..models import SUGGESTION_STATUSES

    form = await request.form()
    status = (form.get("status") or "").strip()
    r = repo()
    if status in SUGGESTION_STATUSES and r.get_suggestion(sid) is not None:
        r.set_suggestion_status(sid, status)         # 'archived' is a status change, never a delete (I6)
    return RedirectResponse(auth.safe_next(form.get("next"), "/develop/inbox"), status_code=303)


@app.post("/develop/inbox/{sid}/ship")
async def inbox_ship(sid: int, request: Request):
    """G7 'you asked -> done': toggle payload['shipped_at'] (a payload timestamp, NOT a
    status enum — it composes with new/read/archived, needs no migration, never deletes)."""
    form = await request.form()
    r = repo()
    s = r.get_suggestion(sid)
    if s is not None:
        shipped = (s.payload or {}).get("shipped_at")
        r.set_suggestion_payload(sid, "shipped_at", None if shipped else utcnow_iso())
    return RedirectResponse(auth.safe_next(form.get("next"), "/develop/inbox"), status_code=303)


@app.post("/develop/inbox/{sid}/ack")
async def inbox_ack(sid: int, request: Request):
    """Alyssa dismisses the 'it's live now' ribbon — writes payload['ack_seen'] (a write,
    never a delete, I6). Her channel, her acknowledgment (I7)."""
    form = await request.form()
    r = repo()
    if r.get_suggestion(sid) is not None:
        r.set_suggestion_payload(sid, "ack_seen", utcnow_iso())
    return RedirectResponse(auth.safe_next(form.get("next"), "/"), status_code=303)


# ---------------------------------------------------------------------------
# Cross-device sync (G6.1 T3) — the local instance pulls new captures from the
# Railway hub. Lives under Develop (the system's self-observation/maintenance area).
# ---------------------------------------------------------------------------
@app.get("/develop/sync", response_class=HTMLResponse)
def sync_page(request: Request):
    r = repo()
    s = r.get_settings()
    recent = [{"summary": d.summary, "when": d.created_at}
              for d in r.list_decisions(limit=200) if d.event_type == "sync"][:10]
    return templates.TemplateResponse(request, "sync.html", _ctx(
        request, hub_url=s.get("sync_hub_url", ""), last_sync_id=s.get("last_sync_id", 0),
        recent=recent, total=r.count_listings(), dataset_label=databases.current_label(),
        sync_floor=s.get("sync_not_before"), sync_paused=s.get("sync_hub_paused"),
        hub_token_set=bool((os.environ.get("NEST_HUB_TOKEN") or "").strip())))   # G15.3: set/unset only, never the value


@app.post("/develop/sync")
async def sync_now(request: Request):
    from ..models import DecisionLog

    form = await request.form()
    r = repo()
    s = r.get_settings()
    hub = (form.get("hub_url") or s.get("sync_hub_url") or "").strip()
    follow = bool(form.get("follow"))                # G17: follow the hub's newly served dataset
    if hub:
        r.set_setting("sync_hub_url", hub)
        try:
            services.pull_sync(r, hub, None, follow=follow,
                               follow_uid=(form.get("follow_uid") if follow else None))
        except PermissionError as exc:               # G15.3: the hub refused (401) — say what to fix
            r.log_decision(DecisionLog(
                event_type="sync",
                summary=f"Sync from the hub failed: {exc} Nothing changed locally.",
                payload={"hub": hub, "error": "hub_auth"},
            ))
        except Exception as exc:                     # never swallow — log the failure honestly (I3)
            r.log_decision(DecisionLog(
                event_type="sync",
                summary=f"Sync from the hub failed: {type(exc).__name__}. Nothing changed locally.",
                payload={"hub": hub, "error": type(exc).__name__},
            ))
    return RedirectResponse("/develop/sync", status_code=303)


# ---------------------------------------------------------------------------
# The brain — eval harness (G8). Under Develop (the system observing itself): replay
# every scoring engine over her fossil record and show, honestly, whether the LLM-
# augmented engine beats the transparent baseline before it may become default.
# ---------------------------------------------------------------------------
@app.get("/develop/eval", response_class=HTMLResponse)
def eval_page(request: Request):
    from ..scoring import available_engines, evaluation
    from ..sources import llm

    r = repo()
    settings = r.get_settings()
    data = evaluation.replay(r)
    enriched = sum(1 for l in r.list_listings() if (l.attributes or {}).get("llm_features"))
    no_text = sum(1 for l in r.list_listings() if not ((l.title or "") + (l.notes or "")).strip())
    outbound = [{"summary": d.summary, "when": d.created_at}
                for d in r.list_decisions(limit=400) if d.event_type == "outbound_llm"][:8]
    return templates.TemplateResponse(request, "eval.html", _ctx(
        request, data=data, engines=available_engines(), active=settings.get("engine") or "weighted_rule_v0",
        llm_available=llm.get_provider(settings).available(settings),
        llm_model=settings.get("llm_model") or llm.DEFAULT_MODEL,
        enriched=enriched, no_text=no_text, total=r.count_listings(), outbound=outbound,
    ))


@app.get("/develop/coverage", response_class=HTMLResponse)
def coverage_page(request: Request):
    """G9 data-foundation coverage: the honest DB-wide numbers (descriptions, decisive
    fields, entities, snapshots, history/transit/media) + the migration/backfill record.
    'Did it help' is a measured number here, never a claim."""
    from .. import data_foundation

    r = repo()
    conn = r._conn()
    try:
        cov = data_foundation.coverage(conn)
    finally:
        conn.close()
    events = [{"type": d.event_type, "summary": d.summary, "when": d.created_at}
              for d in r.list_decisions(limit=600)
              if d.event_type in ("migration", "backfill")][:12]
    return templates.TemplateResponse(request, "coverage.html", _ctx(
        request, cov=cov, events=events, archive=str(_ARCHIVE_DIR),
        archive_exists=_ARCHIVE_DIR.is_dir(),
    ))


@app.post("/develop/backfill")
async def coverage_backfill(request: Request):
    """Re-run the archive backfill over the locally-captured detail pages (idempotent:
    fills only NULLs, dedups snapshots). Runs the current parser, so re-running after a
    parser change re-derives from the stored captures — never re-visits StreetEasy (I2)."""
    from .. import data_foundation

    files = sorted(str(p) for p in _ARCHIVE_DIR.glob("raw-*.json")) if _ARCHIVE_DIR.is_dir() else []
    r = repo()
    conn = r._conn()
    try:
        tally = data_foundation.backfill_from_archive(conn, files)
        conn.commit()
    finally:
        conn.close()
    services.rescore_all(r, reason="g9 archive backfill")
    return RedirectResponse("/develop/coverage", status_code=303)


def _vision_photo_src(local_path):
    """Web src for a locally-stored gallery photo, reusing the /media/<name> route."""
    if not local_path:
        return None
    return "/media/" + os.path.basename(str(local_path).replace("\\", "/"))


@app.get("/develop/vision", response_class=HTMLResponse)
def vision_lab(request: Request, listing_id: int = 0, model: str = ""):
    """G10 Vision Lab — an engine-testing workbench (NOT a product surface). Shows, for a
    chosen listing, each finalist engine's grounded per-photo output (caption + observed/
    inferred features + red flags + labelled appeal) side by side, plus the corpus report.
    GET makes NO vision calls (safe to refresh) — it reads only cached results (§4)."""
    import json as _json

    from ..vision import available_vision_engines, provider as _vp
    from ..vision import store as _vstore

    r = repo()
    settings = r.get_settings()
    model = model or settings.get("vision_model") or _vp.DEFAULT_MODEL
    engines = available_vision_engines()

    conn = r._conn()
    try:
        # listings that have READABLE gallery photos (local file OR CDN url) — a CDN-only listing
        # must appear in the picker, or a freshly captured place can't even be selected for analysis.
        pickable = [dict(row) for row in conn.execute(
            "SELECT l.id, l.address, COUNT(m.id) n FROM listings l "
            "JOIN listing_media m ON m.listing_id=l.id AND " + _vstore.readable_gallery("m") +
            " GROUP BY l.id ORDER BY l.id DESC LIMIT 300").fetchall()]
        cov = _vstore.coverage(conn)
        listing = r.get_listing(listing_id) if listing_id else None
        photos, by_engine = [], {}
        if listing is not None:
            media = [dict(m) for m in conn.execute(
                "SELECT id, local_path, source_url, position FROM listing_media "
                "WHERE listing_id=? AND " + _vstore.readable_gallery() + " ORDER BY position, id",
                (listing_id,)).fetchall()]
            # local file first; a CDN-only photo (no local archive) renders straight from its url —
            # otherwise src="" and we'd be leaning on a flaky empty-src onerror to recover.
            photos = [{"media_id": m["id"],
                       "src": _vision_photo_src(m["local_path"]) or m["source_url"],
                       "cdn": m["source_url"]} for m in media]
            for eng in engines:
                results = {res["media_id"]: res for res in _vstore.list_listing_vision(conn, listing_id, eng, model)}
                by_engine[eng] = {"per_media": results,
                                  "analyzed": sum(1 for v in results.values() if v.get("parse_status") == "analyzed")}
    finally:
        conn.close()

    report = settings.get("vision_corpus_report")
    if isinstance(report, str):
        try:
            report = _json.loads(report)
        except (TypeError, ValueError):
            report = None

    from ..vision import jobs as _vjobs
    from ..vision.engines import survivor_estimate
    conn2 = r._conn()
    try:
        mine_est = survivor_estimate(conn2, 8)
    finally:
        conn2.close()
    mine_est["est_cost"] = round(mine_est["survivors"] * 0.02, 2)   # rough ~$/photo estimate
    return templates.TemplateResponse(request, "vision.html", _ctx(
        request, engines=engines, model=model, models=list(_vp.SUPPORTED_MODELS),
        vision_available=_vp.available_vision(settings), pickable=pickable, listing=listing,
        photos=photos, by_engine=by_engine, cov=cov, report=report, mine_est=mine_est,
        job=_vjobs.status(), busy=request.query_params.get("busy"),
    ))


@app.post("/develop/vision/analyze")
async def vision_analyze(request: Request):
    """Kick off per-listing vision analysis as a BACKGROUND job (single-flight) — it runs
    in a daemon thread so it NEVER blocks the web worker; the Lab polls progress + can Stop
    it. Cache-first (repeats free), every call logged. Only one vision job at a time."""
    from ..vision import analyze_listing, available_vision_engines, jobs
    from ..vision import provider as _vp
    from ..vision.engines import _gallery_media

    form = await request.form()
    listing_id = _int(form.get("listing_id")) or 0
    engine = (form.get("engine") or "").strip()
    which = [engine] if engine and engine != "__all__" else available_vision_engines()
    r0 = repo()
    model = (form.get("model") or "").strip() or r0.get_settings().get("vision_model") or _vp.DEFAULT_MODEL
    qs = f"?listing_id={listing_id}&model={model}"

    if listing_id and which:
        conn = r0._conn()
        try:
            nphotos = len(_gallery_media(conn, listing_id))
        finally:
            conn.close()

        def run(cancel, bump):
            rr = repo()                          # the thread gets its OWN repo / db connections
            for eng in which:
                if cancel.is_set():
                    break
                analyze_listing(rr, listing_id, engine_name=eng, model=model,
                                cancel=cancel, progress=bump)

        ok, _snap = await run_in_threadpool(jobs.start, "analyze", f"#{listing_id} · {len(which)} engine(s)",
                                            nphotos * len(which), run)
        if not ok:
            qs += "&stale=1" if _snap == "dataset-changed" else "&busy=1"
    return RedirectResponse("/develop/vision" + qs, status_code=303)


@app.post("/develop/vision/eval")
async def vision_eval(request: Request):
    """Run the CORPUS-WIDE per-engine measurement as a BACKGROUND job (single-flight,
    cancellable) — grounded accuracy / fabrication / coverage over the sampled photos.
    Cache-first + logged. Never blocks the web worker."""
    from ..vision import available_vision_engines, run_corpus_eval, jobs
    from ..vision import provider as _vp

    form = await request.form()
    r0 = repo()
    model = (form.get("model") or "").strip() or r0.get_settings().get("vision_model") or _vp.DEFAULT_MODEL
    engines = [e for e in available_vision_engines() if e != "vision_baseline_v1"]
    n_sample = 48
    from ..vision.evaluation import _target_media
    conn = r0._conn()
    try:
        n_targets = len(_target_media(conn, n_sample))     # DB-only (no vision calls) — safe inline
    finally:
        conn.close()

    def run(cancel, bump):
        rr = repo()
        run_corpus_eval(rr, engines, model, n=n_sample, cancel=cancel, progress=bump)

    ok, _snap = await run_in_threadpool(jobs.start, "eval", f"corpus eval · {len(engines)} engines",
                                        n_targets * len(engines), run)
    return RedirectResponse("/develop/vision" + (("?stale=1" if _snap == "dataset-changed" else "?busy=1")
                                                 if not ok else ""), status_code=303)


@app.post("/develop/vision/stop")
async def vision_stop(request: Request):
    """Signal the running vision job to cancel (it stops between photos, keeping what's done)."""
    from ..vision import jobs
    jobs.stop()
    form = await request.form()
    return RedirectResponse(auth.safe_next(form.get("next"), "/develop/vision"), status_code=303)


@app.get("/develop/vision/status")
def vision_status():
    """Live job progress for the Lab's poller (JSON). Cheap; makes NO vision calls."""
    from ..vision import jobs
    return JSONResponse(jobs.status() or {"status": "idle"})


@app.post("/develop/vision/mine")
async def vision_mine(request: Request):
    """G12: mine the WHOLE photo library through the cost-controlled pre-filter (soft cap-K),
    as a single-flight background job. Cache-first + resumable; the survivor count + a rough
    estimate are spend-confirmed client-side before this runs (I7 — a large paid run)."""
    from ..vision import jobs, provider as _vp
    from ..vision.engines import mine_library, survivor_estimate

    form = await request.form()
    r0 = repo()
    engine = (form.get("engine") or "vision_ledger_v1").strip()
    model = (form.get("model") or "").strip() or r0.get_settings().get("vision_model") or _vp.DEFAULT_MODEL
    k = _int(form.get("k")) or 8
    conn = r0._conn()
    try:
        est = survivor_estimate(conn, k)
    finally:
        conn.close()

    def run(cancel, bump):
        # new_pass: the mine live-refreshes its listing list each pass (the Human captures while it
        # runs), so the progress denominator is re-baselined per pass instead of growing past 100%.
        mine_library(repo(), engine, model, k=k, cancel=cancel, progress=bump,
                     new_pass=jobs.new_pass)

    ok, _snap = await run_in_threadpool(jobs.start, "mine", f"mine library · {engine} · {model} · K={k}",
                                        est["survivors"], run)
    return RedirectResponse("/develop/vision" + (("?stale=1" if _snap == "dataset-changed" else "?busy=1")
                                                 if not ok else ""), status_code=303)


# ---------------------------------------------------------------------------
# G18 — reading listing descriptions with the LLM (the maker's side of the note job). The job
# itself runs in the background (nest/enrichment/note_jobs.py); a live detail capture queues
# its own description automatically, within a daily cap. These pages make NO LLM call on GET.
# ---------------------------------------------------------------------------
@app.get("/develop/notes", response_class=HTMLResponse)
def notes_page(request: Request):
    """The descriptions' LLM reading for the active dataset: how many are read, queued, never
    read and failed, the ESTIMATED cost of reading the rest, the running job, and the confirmed
    'Read descriptions (LLM)' button. GET makes no LLM call."""
    from ..enrichment import note_evidence, note_jobs
    from ..sources import llm

    r = repo()
    settings = r.get_settings()
    conn = r._conn()
    try:
        cnt = note_jobs.counts(conn, settings)
    finally:
        conn.close()
    return templates.TemplateResponse(request, "notes.html", _ctx(
        request, cnt=cnt, job=note_jobs.status(), dataset_label=databases.current_label(),
        prompt_version=note_evidence.PROMPT_VERSION,
        llm_available=llm.get_provider(settings).available(settings),
        busy=request.query_params.get("busy"), stale=request.query_params.get("stale"),
        unconfirmed=request.query_params.get("unconfirmed")))


@app.post("/develop/notes/read")
async def notes_read(request: Request):
    """Start the maker's LLM reading of every description in the active dataset that has no
    current reading (never read, queued, failed, or read with an older prompt / model), as a
    single-flight BACKGROUND job — the count and the estimated cost are confirmed first (the
    form's ``confirm``). Started through the threadpool, like the vision routes, so waiting
    for the dataset lock never freezes the server."""
    from ..enrichment import note_jobs

    form = await request.form()
    if not form.get("confirm"):
        return RedirectResponse("/develop/notes?unconfirmed=1", status_code=303)
    total = _int(form.get("count")) or 0
    ok, why = await run_in_threadpool(note_jobs.start, "maker", total=total)
    if not ok:
        return RedirectResponse("/develop/notes?" + ("stale=1" if why == "dataset-changed" else "busy=1"),
                                status_code=303)
    return RedirectResponse("/develop/notes", status_code=303)


@app.post("/develop/notes/stop")
async def notes_stop(request: Request):
    """Ask the running note job to stop (between listings; what is read is kept)."""
    from ..enrichment import note_jobs

    note_jobs.stop()
    form = await request.form()
    return RedirectResponse(auth.safe_next(form.get("next"), "/develop/notes"), status_code=303)


@app.get("/develop/notes/status")
def notes_status():
    """Live progress of the note job for the page's poller (JSON). Makes no LLM call."""
    from ..enrichment import note_jobs

    return JSONResponse(note_jobs.status() or {"status": "idle"})


# ---------------------------------------------------------------------------
# G20 — what the photos answer (the maker's side). The paid reading (the survivor, D18) and the $0
# apply run as single-flight background jobs on the vision job runner (nest/vision/jobs.py). These
# pages make NO provider call on GET; a paid run starts only after the count and the ESTIMATED
# cost are confirmed (I3).
# ---------------------------------------------------------------------------
def _photo_model(value) -> str:
    """The model a photo-answer run uses: a supported one named by the form, else the survivor's."""
    from ..vision import photo_answers as _pa
    from ..vision import provider as _vp

    value = (value or "").strip()
    return value if value in _vp.SUPPORTED_MODELS else _pa.READ_MODEL


_PA_PAGE_FLAGS = ("busy", "stale", "unconfirmed", "nokey", "nothing", "changed", "started")


@app.get("/develop/photo-answers", response_class=HTMLResponse)
def photo_answers_page(request: Request, model: str = ""):
    """The photo answers of the active dataset: how many listings hold a photo record and what was
    done with each answer, how many listings have readings / unread gallery photos for the survivor
    at its current version, the ESTIMATED cost of reading the rest, the running job, the $0 'Apply'
    and the confirmed 'Read' buttons. GET makes no provider call ($0)."""
    from ..enrichment import photo_evidence as _pe
    from ..vision import jobs as _vjobs
    from ..vision import photo_answers as _pa
    from ..vision import provider as _vp
    from . import photo_answers_view as _pav

    r = repo()
    settings = r.get_settings()
    model = _photo_model(model)
    conn = r._conn()
    try:
        summary = _pa.summary(conn, _pa.SURVIVOR)
        est = _pa.estimate(conn, _pa.SURVIVOR, model)
        with_readings = len(_pa.listings_with_readings(conn, _pa.SURVIVOR))
    finally:
        conn.close()
    flags = {k: request.query_params.get(k) for k in _PA_PAGE_FLAGS}
    return templates.TemplateResponse(request, "photo_answers.html", _ctx(
        request, summary=summary, est=est, with_readings=with_readings,
        statuses=[(s, summary.get(s, 0), _pav.SUMMARY_WORDS.get(s, s)) for s in _pe.STATUSES],
        job=_vjobs.status(), dataset_label=databases.current_label(), model=model,
        models=list(_vp.SUPPORTED_MODELS), vision_available=_vp.available_vision(settings), **flags))


@app.post("/develop/photo-answers/apply")
async def photo_answers_apply(request: Request):
    """Apply the survivor's STORED readings to the six fields ($0: no photo is read, no provider is
    called) for every listing that has them, as a single-flight background job (cancellable between
    listings). Each changed listing is rescored."""
    from ..vision import jobs, photo_answers as _pa

    r0 = repo()
    conn = r0._conn()
    try:
        ids = _pa.listings_with_readings(conn, _pa.SURVIVOR)
    finally:
        conn.close()
    if not ids:
        return RedirectResponse("/develop/photo-answers?nothing=1", status_code=303)

    def run(cancel, bump):
        out = _pa.apply_all(repo(), listing_ids=ids, cancel=cancel, progress=bump)
        jobs.note(*_pa.run_note(out))         # the counts, and any failed listings (never a silent 'done')

    ok, snap = await run_in_threadpool(jobs.start, "photo-apply", f"apply photo answers · {len(ids)} listing(s) · $0",
                                       len(ids), run)
    if not ok:
        return RedirectResponse("/develop/photo-answers?" + ("stale=1" if snap == "dataset-changed" else "busy=1"),
                                status_code=303)
    return RedirectResponse("/develop/photo-answers?started=1", status_code=303)


@app.post("/develop/photo-answers/read")
async def photo_answers_read(request: Request):
    """PAID: read every unread gallery photo of the active dataset with the survivor (cache-first,
    every call logged at send time and ledgered), then apply what the photos answer — a single-flight
    background job that stops between listings on Stop. Requires the ``confirm`` box (the estimate
    was shown), a configured vision key, and no more unread photos than the page showed (``unread``).
    The run is bounded by the unread photos snapshotted HERE (``unread_plan``): it never sends a photo
    outside that snapshot — one that lands mid-run waits for the next confirmed run."""
    from ..vision import jobs, photo_answers as _pa
    from ..vision import provider as _vp

    form = await request.form()
    if not form.get("confirm"):
        return RedirectResponse("/develop/photo-answers?unconfirmed=1", status_code=303)
    r0 = repo()
    model = _photo_model(form.get("model"))
    if not _vp.available_vision(r0.get_settings()):
        return RedirectResponse("/develop/photo-answers?nokey=1", status_code=303)
    conn = r0._conn()
    try:
        plan = _pa.unread_plan(conn, _pa.SURVIVOR, model)   # the photos this confirm covers, and no others
    finally:
        conn.close()
    n_photos = sum(len(v) for v in plan.values())
    if not plan:
        return RedirectResponse("/develop/photo-answers?nothing=1", status_code=303)
    if n_photos > (_int(form.get("unread")) or 0):
        return RedirectResponse("/develop/photo-answers?changed=1&model=" + model, status_code=303)

    def run(cancel, bump):
        out = _pa.read_and_apply(repo(), plan, model, cancel=cancel, progress=bump)
        jobs.note(*_pa.run_note(out, read=True))

    ok, snap = await run_in_threadpool(
        jobs.start, "photo-read", f"read photo answers · {n_photos} photo(s) in {len(plan)} listing(s) · {model}",
        len(plan), run)
    if not ok:
        return RedirectResponse("/develop/photo-answers?" + ("stale=1" if snap == "dataset-changed" else "busy=1"),
                                status_code=303)
    return RedirectResponse("/develop/photo-answers?started=1&model=" + model, status_code=303)


@app.post("/develop/photo-answers/stop")
async def photo_answers_stop(request: Request):
    """Ask the running vision job to stop (between listings; what was read is kept and applied)."""
    from ..vision import jobs

    jobs.stop()
    return RedirectResponse("/develop/photo-answers", status_code=303)


@app.get("/develop/photo-answers/status")
def photo_answers_status():
    """Live progress of the vision job runner for the page's poller (JSON). No provider call."""
    from ..vision import jobs

    return JSONResponse(jobs.status() or {"status": "idle"})


# ---------------------------------------------------------------------------
# G20 — the photo labeling lab (temporary, maker-only; nest/vision/label_lab.py). The Human labels photos
# against the survivor's pre-analysis; the labels (append-only, in the lab directory) teach the reader.
# Only when NEST_PHOTO_LAB_DIR is set (its own local instance on a scratch copy, or the hub's own folder
# <NEST_DATA_DIR>/photo-lab); no provider call, no DB write.
# ---------------------------------------------------------------------------
def _lab_render(request, d, status_code=200, **ctx):
    """Render the lab page with its interface language (D25): ``t`` (markup), ``tp`` (plain, for
    attributes and the page script), ``tf`` (with %(name)s values) and ``tcode`` (a code / question,
    whose code stays visible). The translations come from the lab directory's local file; the English
    original is the key, and is shown alone when a string has no translation or the mode is English."""
    from markupsafe import Markup, escape

    from ..vision import label_lab as _ll

    # a "translation" identical to the original (a name such as Claude) is shown once, not twice
    locale = {k: v for k, v in _ll.load_locale(d).items() if v.strip() != k.split(":", 1)[-1].strip() and v.strip() != k}
    mode = _ll.lang_mode(request.cookies.get(_ll.LANG_COOKIE, ""), locale)

    def tp(en):
        tr = locale.get(en)
        if mode == "en" or not tr:
            return en
        return tr if mode == _ll.LOCALE_LANG else "%s / %s" % (tr, en)

    def t(en):
        tr = locale.get(en)
        if mode == "en" or not tr:
            return escape(en)
        if mode == _ll.LOCALE_LANG:
            return escape(tr)
        return Markup('%s<span class="te">%s</span>') % (tr, en)

    def tf(en, **kw):
        tr = locale.get(en)
        vals = {k: escape(v) for k, v in kw.items()}       # escape() keeps safe markup (a translated name) as it is
        if mode == "en" or not tr:
            return Markup(escape(en)) % vals
        if mode == _ll.LOCALE_LANG:
            return Markup(escape(tr)) % vals
        return Markup('%s<span class="te">%s</span>') % (Markup(escape(tr)) % vals, Markup(escape(en)) % vals)

    english = _ll.code_keys()

    def tcode(key):
        en = english.get(key, key.split(":", 1)[-1])
        tr = locale.get(key)
        sentence = key.split(":", 1)[0] in _ll.SENTENCE_KINDS
        if mode == "en" or not tr:
            return escape(en)
        if sentence:
            return escape(tr) if mode == _ll.LOCALE_LANG else Markup('%s<span class="te">%s</span>') % (tr, en)
        return Markup("%s (%s)") % (tr, en) if mode == _ll.LOCALE_LANG else Markup("%s &middot; %s") % (tr, en)

    ctx.update(t=t, tp=tp, tf=tf, tcode=tcode, lang_mode=mode, has_locale=bool(locale),
               locale_lang=_ll.LOCALE_LANG, lang_cookie=_ll.LANG_COOKIE,
               codes_html={k: str(tcode(k)) for k in english})
    return templates.TemplateResponse(request, "photo_lab.html", _ctx(request, **ctx), status_code=status_code)


def _lab():
    """(lab directory, items, latest labels), or (None, [], {}) when the lab is not set up."""
    from ..vision import label_lab as _ll

    d = _ll.lab_dir()
    if d is None or not d.is_dir():
        return None, [], {}
    return d, _ll.load_items(d), _ll.latest_labels(d)


@app.get("/develop/photo-lab", response_class=HTMLResponse)
def photo_lab_index(request: Request, batch: str = "", show: str = ""):
    """The lab's start page: progress per batch, and every photo with its state."""
    from ..vision import label_lab as _ll

    d, items, labels = _lab()
    batches = _ll.progress(items, labels)
    if batch:
        items = [i for i in items if i["batch"] == batch]
    if show == "blind":                                  # the blind set's photos, in the order given (D34)
        order = {k: n for n, k in enumerate(_ll.blind_set(d)["keys"])} if d else {}
        items = sorted((i for i in items if i["key"] in order), key=lambda i: order[i["key"]])
    elif show == "todo":
        items = [i for i in items if i["key"] not in labels]
    elif show == "changed":
        items = [i for i in items if _ll.differs(labels.get(i["key"]))]
    first = _ll.neighbour(items, labels, None, 1, unlabeled_only=True) if items else None
    return _lab_render(
        request, d, mode="index", lab=str(d) if d else None, batches=batches, items=items, labels=labels,
        batch=batch, show=show, first=first, unreadable=_ll.unreadable_lines(d) if d else 0,
        differs={k: _ll.differs(r) for k, r in labels.items()},
        has_blind_set=bool(d and _ll.blind_set(d)["keys"]))      # D35 retired it: no link to an empty list


def _lab_blind(d, item):
    """The deep readers' readings of this photo and of its listing as blind sides A / B (D30), the Human's vote,
    and whether the sides have been revealed. Empty unless exactly two models read the photo."""
    from ..vision import deep_reader as _dr

    view = _dr.View(d)
    pair, recs, ids = view.pair(item["key"])
    if pair is None:
        return {"blind": None, "revealed": False}
    lkey = (item.get("batch"), item.get("listing_id"))
    lsum = _dr.latest_reader_listings(d).get(lkey) or {}
    lpair = None
    if len(lsum) == 2:
        oldest = min(_dr._t(r.get("labeled_at")) for r in lsum.values())
        lpair = _dr.blind_pair(d, "listing:%s:%s" % lkey, list(lsum), salt=view.salt,
                               epoch=sum(1 for t in view.times if t < oldest))
    vote, stale = _dr.vote_for(d, item["key"], recs, ids)
    return {"blind": {"A": recs["A"], "B": recs["B"], "pair": pair, "ids": ids},
            "blind_listing": {"A": lsum[lpair["A"]], "B": lsum[lpair["B"]], "pair": lpair,
                              "revealed": view.revealed([lsum[lpair["A"]], lsum[lpair["B"]]])}
            if lpair else None,
            "vote": vote, "vote_stale": stale, "revealed": view.revealed(recs.values())}


def _lab_prefill_hidden(d, item, blind) -> bool:
    """Whether this photo's pre-fill is hidden (the blind set, D34): while its blind pair is not revealed, and,
    before any pair exists, until the Human's first reveal (a reading may still come, and a label made over the
    pre-fill would not be from scratch). After a reveal a photo still without a pair (one model read it, or
    none) gets its pre-fill back, as the page promises (patrol 2026-11-23: it stayed hidden for good)."""
    from ..vision import deep_reader as _dr
    from ..vision import label_lab as _ll

    if not _ll.in_blind_set(d, item):
        return False
    if blind.get("blind"):
        return not blind.get("revealed")
    return not _dr.revealed(d)


def _lab_item_page(request, d, items, labels, item, batch, *, saved="", err="", draft=None, base=None,
                   status_code=200, voted="", vote_err="", vote_draft=None):
    """The labeling page for ``item``: the newest label (or, after a refused or conflicting save, the
    ``draft`` exactly as it was typed, so nothing typed is ever lost)."""
    from ..vision import label_lab as _ll

    key = item["key"]
    scope = batch or None
    in_scope = [i for i in items if scope is None or i["batch"] == scope]
    newest = labels.get(key)
    label = {"human": draft} if draft is not None else newest
    claude = _ll.latest_claude(d).get(key)
    shown = _ll.shown_label(item, claude)
    summary = _ll.latest_claude_listings(d).get((item.get("batch"), item.get("listing_id")))
    blind = _lab_blind(d, item)
    hidden_prefill = _lab_prefill_hidden(d, item, blind)
    if hidden_prefill:
        # the blind set (D34): no pre-fill until the reveal; the Human labels from scratch
        claude, shown, summary = None, {}, None
    if blind.get("blind") and not blind.get("revealed"):
        # the pre-fill may share a model with a blind side: no model id reaches the page (review r2 C18)
        shown = {k: v for k, v in (shown or {}).items() if k != "model"}
    return _lab_render(
        request, d, status_code=status_code, mode="item", lab=str(d), item=item, label=label,
        shown=shown, claude=claude, listing_summary=(summary or {}).get("summary"),
        listing_summary_at=(summary or {}).get("labeled_at"), saved_at=(newest or {}).get("saved_at"),
        spec=_ll.form_spec(), base=(newest or {}).get("saved_at", "") if base is None else base,
        prev_key=_ll.neighbour(items, labels, key, -1, batch=scope),
        next_key=_ll.neighbour(items, labels, key, 1, batch=scope),
        next_todo=_ll.neighbour(items, labels, key, 1, unlabeled_only=True, batch=scope),
        index=[i["key"] for i in in_scope].index(key) + 1 if item in in_scope else 0, total=len(in_scope),
        done=sum(1 for i in in_scope if i["key"] in labels),
        batch=batch, saved=saved, err=err, history=[r for r in _ll.label_history(d) if r["key"] == key],
        voted=voted, vote_err=vote_err, vote_draft=vote_draft, hidden_prefill=hidden_prefill, **blind)


@app.get("/develop/photo-lab/item", response_class=HTMLResponse)
def photo_lab_item(request: Request, key: str = "", batch: str = "", saved: str = "", voted: str = ""):
    """One photo to label: the photo, its listing's other photos, the pre-analysis and the form."""
    d, items, labels = _lab()
    item = next((i for i in items if i["key"] == key), None)
    if d is None or item is None:
        return RedirectResponse("/develop/photo-lab", status_code=303)
    return _lab_item_page(request, d, items, labels, item, batch, saved=saved, voted=voted)


@app.post("/develop/photo-lab/vote")
async def photo_lab_vote(request: Request):
    """The Human's blind vote on the two deep readings of one photo (D30): a new line; the newest counts."""
    from ..vision import deep_reader as _dr
    from ..vision import label_lab as _ll

    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    d, items, labels = _lab()
    key = (form.get("key") or "").strip()
    batch = (form.get("batch") or "").strip()
    item = next((i for i in items if i["key"] == key), None)
    if d is None or item is None:
        return RedirectResponse("/develop/photo-lab", status_code=303)
    pair, recs, ids = _dr.current_pair(d, key)
    draft = {"choice": form.get("choice") or "", "note": form.get("vote_note") or ""}
    # a refused vote comes back inside the comparison with what was typed; the label form is not touched
    if pair is None:
        return _lab_item_page(request, d, items, labels, item, batch, vote_err=_ll.VOTE_NO_PAIR,
                              vote_draft=draft, status_code=422)
    if (form.get("a_id") or "") != ids["A"] or (form.get("b_id") or "") != ids["B"]:
        # the note comes back; the choice does not: it judged other readings (review r2 C21)
        return _lab_item_page(request, d, items, labels, item, batch, vote_err=_ll.VOTE_STALE,
                              vote_draft={"choice": "", "note": draft["note"]}, status_code=409)
    # the page showed Claude's pre-fill unless the blind set hid it: such a vote is not blind (D35; patrol
    # 2026-11-23), since the pre-fill can match one side. Claude's words reach the page as the photo's label, as
    # the listing's summary, or inside the Human's own label saved over Claude's pre-fill (the form shows it)
    # the pre-fill is hidden only in the blind set; the Human's own label is on the form whatever is hidden
    shown_claude = (_ll.latest_claude(d).get(key) is not None
                    or _ll.latest_claude_listings(d).get((item.get("batch"), item.get("listing_id"))) is not None)
    prefill_visible = (shown_claude and not _lab_prefill_hidden(d, item, _lab_blind(d, item))) \
        or (labels.get(key) or {}).get("shown_source") == "claude"
    try:
        _dr.save_vote(d, key, draft["choice"], draft["note"], pair, ids,
                      blind=not _dr.is_revealed(d, recs.values()) and not prefill_visible,
                      prefill_visible=prefill_visible)
    except _ll.LabError as exc:
        return _lab_item_page(request, d, items, labels, item, batch, vote_err=str(exc), vote_draft=draft,
                              status_code=422)
    return RedirectResponse("/develop/photo-lab/item?" + urlencode({"key": key, "batch": batch, "voted": key})
                            + "#blind", status_code=303)


@app.post("/develop/photo-lab/reveal")
async def photo_lab_reveal(request: Request):
    """Name the blind sides from now on (D30): a line in the votes file; the votes themselves are unchanged."""
    from ..vision import deep_reader as _dr

    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    d, _items, _labels = _lab()
    if d is not None:
        _dr.reveal(d)
    return RedirectResponse("/develop/photo-lab/agreement#blind", status_code=303)


@app.post("/develop/photo-lab/item")
async def photo_lab_save(request: Request):
    """Save one label (a new line; earlier labels stay), then go on to the next unlabeled photo
    (``go=stay`` keeps this one). A refused save, or one made from a page loaded before a newer save of
    the same photo (``base``: another tab), is NOT stored: the page comes back with everything as typed."""
    from ..vision import label_lab as _ll

    if not auth.same_origin(request):
        return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    form = await request.form()
    d, items, labels = _lab()
    key = (form.get("key") or "").strip()
    batch = (form.get("batch") or "").strip()
    item = next((i for i in items if i["key"] == key), None)
    if d is None or item is None:
        return RedirectResponse("/develop/photo-lab", status_code=303)
    newest = (labels.get(key) or {}).get("saved_at", "")
    if (form.get("base") or "") != newest:
        return _lab_item_page(
            request, d, items, labels, item, batch, draft=_ll.draft_from_form(form), base=newest,
            err=_ll.STALE_SAVE, status_code=409)
    try:
        human = _ll.parse_form(item, form)
    except _ll.LabError as exc:
        return _lab_item_page(request, d, items, labels, item, batch, draft=_ll.draft_from_form(form),
                              err=str(exc), status_code=422)
    try:
        seconds = float(form.get("seconds") or "")
    except ValueError:
        seconds = None
    # record as 'shown' the pre-fill this page displayed, not a newer one written while it was open (r3 C4)
    shown_at = (form.get("shown_at") or "").strip()
    claude_rec = next((r for r in reversed(_ll.claude_history(d)) if r["key"] == key and r.get("labeled_at") == shown_at),
                      None) if shown_at else None
    if claude_rec is None and not shown_at:
        claude_rec = None if (form.get("shown_none") or "") == "1" else _ll.latest_claude(d).get(key)
    # a page that showed no pre-fill (the blind set) records none: every field is the Human's own (D34)
    shown = None if (form.get("shown_hidden") or "") == "1" else _ll.shown_label(item, claude_rec)
    _ll.save_label(d, item, human, seconds, shown=shown)
    labels[key] = True
    back = "/develop/photo-lab/item?" + urlencode({"key": key, "batch": batch})
    if form.get("go") == "stay":
        return RedirectResponse(back + "&" + urlencode({"saved": key}), status_code=303)
    nxt = _ll.neighbour(items, labels, key, 1, unlabeled_only=True, batch=batch or None)
    if nxt is None:
        return RedirectResponse(back + "&saved=all", status_code=303)
    return RedirectResponse("/develop/photo-lab/item?" + urlencode({"key": nxt, "batch": batch, "saved": key}),
                            status_code=303)


@app.get("/develop/photo-lab/image")
def photo_lab_image(key: str = "", m: int = 0):
    """A photo of an item's listing — only a file or a CDN url the manifest names (never any other path)."""
    d, items, _labels = _lab()
    item = next((i for i in items if i["key"] == key), None)
    if d is None or item is None:
        return JSONResponse({"error": "no such item"}, status_code=404)
    files = item["image"] if not m or m == item["media_id"] else next(
        (p for p in (item.get("listing") or {}).get("photos") or [] if p.get("media_id") == m), None)
    if not files:
        return JSONResponse({"error": "not a photo of this listing"}, status_code=404)
    local = files.get("local")
    if local and os.path.isfile(local):
        import mimetypes
        kind = mimetypes.guess_type(local)[0] or ("image/webp" if local.lower().endswith(".webp") else None)
        return FileResponse(local, media_type=kind, headers={"Cache-Control": "private, max-age=3600"})
    if (files.get("url") or "").lower().startswith("https://"):
        return RedirectResponse(files["url"], status_code=302)
    return JSONResponse({"error": "no file for this photo"}, status_code=404)


@app.get("/develop/photo-lab/agreement", response_class=HTMLResponse)
def photo_lab_agreement(request: Request):
    """How the pre-analysis agrees with the Human's labels, per item and per question."""
    from ..vision import label_lab as _ll

    from ..vision import deep_reader as _dr

    d, items, labels = _lab()
    deep = None
    if d is not None and _dr.latest_readings(d):
        view = _dr.View(d)
        truth = _dr.truth_agreement(d, view)
        counts = {k: truth.pop(k, 0) for k in ("hidden", "not_compared", "over_prefill")}
        deep = {"tally": _dr.tally(d, view), "revealed": _dr.revealed(d), "truth_hidden": counts["hidden"],
                "truth_not_compared": counts["not_compared"], "truth_over_prefill": counts["over_prefill"],
                "truth": truth, "spend": _dr.spend(d), "photos": len(view.readings),
                "hidden": _dr.unrevealed_pairs(d, view)}
    return _lab_render(request, d, mode="agreement", lab=str(d) if d else None,
                       agree=_ll.agreement(items, labels), batches=_ll.progress(items, labels),
                       vs_claude=_ll.claude_agreement(labels), deep=deep)


@app.get("/develop/photo-lab/strings", response_class=HTMLResponse)
def photo_lab_strings(request: Request):
    """Every interface string of the lab beside its translation, for the Human's one-time review (D25)."""
    from ..vision import label_lab as _ll

    d, _items, _labels = _lab()
    locale = _ll.load_locale(d)
    rows = [{"key": k, "en": en, "tr": locale.get(k, ""), "missing": k not in locale}
            for k, en in _ll.ui_strings()]
    return _lab_render(request, d, mode="strings", lab=str(d) if d else None, strings=rows)


@app.get("/develop/photo-lab/export")
def photo_lab_export():
    """Every label line (the full append-only history) as JSON, for a download."""
    from ..vision import label_lab as _ll

    d = _ll.lab_dir()
    if d is None:
        return JSONResponse({"error": "the lab is not set up"}, status_code=404)
    return JSONResponse({"exported_at": _ll.now_iso(), "labels": _ll.label_history(d)},
                        headers={"Content-Disposition": "attachment; filename=photo-labels.json"})


@app.get("/develop/costs", response_class=HTMLResponse)
def costs_dashboard(request: Request):
    """G12 Track B — the API spend monitor. Estimated $ (usage x a published-price table,
    labelled ESTIMATE — never the provider's real bill) by provider / step / day, call +
    token totals, an unpriced counter, and a link to the raw send-time audit on /memory."""
    from .. import costs as _costs

    r = repo()
    conn = r._conn()
    try:
        data = _costs.dashboard(conn, r.get_settings())
    finally:
        conn.close()
    # G17: each dataset keeps its own ledger; show every dataset's total beside this one.
    spend = [{"label": row["label"], "active": row["active"], **(row.get("spend") or {"cost": 0.0, "calls": 0})}
             for row in databases.listing()["databases"]]
    return templates.TemplateResponse(request, "costs.html", _ctx(
        request, d=data, dataset_spend=spend, dataset_label=databases.current_label(),
        all_cost=sum(x["cost"] for x in spend)))


@app.post("/develop/costs/reprice")
async def costs_reprice(request: Request):
    """Recompute every ledger row's estimate from its stored raw usage x the CURRENT price
    table (a price change never rewrites the tokens — only the estimate). Append-only safe."""
    from .. import costs as _costs

    _costs.reprice(repo())
    return RedirectResponse("/develop/costs", status_code=303)


@app.post("/develop/enrich")
async def enrich_backfill(request: Request):
    """Run the LLM grounded-feature backfill (dormant no-op without a key). Each real call
    is logged (I3); cached, so it is cheap + idempotent."""
    from ..models import DecisionLog

    form = await request.form()
    r = repo()
    tally = services.backfill_llm(r, limit=_int(form.get("limit")))
    r.log_decision(DecisionLog(event_type="enrich",
                               summary=f"LLM feature backfill: {tally['extracted']} enriched, "
                                       f"{tally['features']} features, {tally['no_text']} without text.",
                               payload=tally))
    return RedirectResponse("/develop/eval", status_code=303)


@app.post("/develop/engine")
async def set_engine(request: Request):
    """The director's Pick: flip the active scoring engine. Reversible (I7); the baseline
    stays a living fossil. A new engine never becomes default without this explicit act."""
    from ..models import DecisionLog
    from ..scoring import available_engines

    form = await request.form()
    name = (form.get("engine") or "").strip()
    r = repo()
    if name in available_engines():
        r.set_setting("engine", name)
        r.log_decision(DecisionLog(event_type="preference_edit",
                                   summary=f"Active scoring engine set to '{name}' (director's Pick).",
                                   payload={"engine": name}))
        services.rescore_all(r, reason=f"engine -> {name}")
    return RedirectResponse("/develop/eval", status_code=303)


# ---------------------------------------------------------------------------
# Fossils (archived / rejected) + memory (decision log)
# ---------------------------------------------------------------------------
@app.get("/fossils", response_class=HTMLResponse)
def fossils(request: Request):
    r = repo()
    pairs = services.ranked(r, statuses=["rejected"])
    rows = [{"listing": l, "score": s, "reason": r.latest_reject_reason(l.id)} for l, s in pairs]
    return templates.TemplateResponse(request, "fossils.html", _ctx(request, rows=rows))


@app.get("/memory", response_class=HTMLResponse)
def memory(request: Request):
    return templates.TemplateResponse(request, "memory.html", _ctx(
        request, decisions=repo().list_decisions(limit=300),
    ))


@app.post("/dev/load-samples")
def dev_load_samples():
    load_samples(repo())
    return RedirectResponse("/", status_code=303)
