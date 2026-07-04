"""FastAPI application: routes wiring the heart loop together.

    set preferences -> add/paste listings -> score & rank -> compare
        -> feedback (like/reject/save/undecided + reason) -> flows back -> record

Every route is a thin adapter over ``repository`` / ``services`` / ``feedback``.
"""
from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import services, suggestions
from ..config import APP_NAME, STATIC_DIR, TEMPLATES_DIR, get_secret
from ..feedback import apply_feedback
from ..models import FEEDBACK_KINDS, PREFERENCE_TIERS, Listing
from ..repository import Repository
from ..seed import DEFAULT_SETTINGS, ensure_seeded, load_samples
from ..sources import available_discovery_sources, available_sources, get_source

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Seed default preferences + NYC placeholder settings on first run (never
    # clobbers Alyssa's edits). No samples — her data stays clean.
    ensure_seeded(Repository())
    yield


app = FastAPI(title=f"{APP_NAME} — apartment finder for Alyssa", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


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


def build_bookmarklet(endpoint: str) -> str:
    ep = json.dumps((endpoint or DEFAULT_CAPTURE_ENDPOINT).strip())   # safe JS string literal
    return (
        "javascript:(function(){"
        "var EP=" + ep + ";"
        "var P={url:location.href,title:document.title,kind:'auto',"
        "html:document.documentElement.outerHTML};"
        "function fb(){alert('Nest capture: could not reach '+EP+'. Make sure that server is "
        "running and reachable, then retry \\u2014 or install the browser extension, or save "
        "the page (Ctrl+S) and import it.');}"
        "try{fetch(EP,{method:'POST',mode:'cors',"
        "headers:{'Content-Type':'application/json'},body:JSON.stringify(P)})"
        ".then(function(r){if(!r.ok){throw new Error('bad');}return r.json().catch(function(){return null;});})"
        ".then(function(j){var a=(j&&j.added!=null)?j.added:'?';var e=(j&&j.enriched!=null)?j.enriched:0;"
        "var t=(j&&j.total!=null)?j.total:'?';"
        "alert('Nest captured: +'+a+' new, '+e+' enriched. Total '+t+'. See your Listings.');})"
        ".catch(fb);}catch(e){fb();}})();"
    )


templates.env.globals["capture_bookmarklet"] = build_bookmarklet(DEFAULT_CAPTURE_ENDPOINT)

# CORS is scoped to the /capture route only, and only for the StreetEasy origins the
# bookmarklet / extension post from (origin-based, so it works whether the request
# lands on the local server or the Railway hub — the extension runs on streeteasy.com).
_CAPTURE_ORIGINS = {"https://streeteasy.com", "https://www.streeteasy.com"}

# G6.1 T3: a light, generous per-IP rate limit on the OPEN /capture write endpoint —
# a zero-login guard so a flood can't run up the DB / dedup cost. In-memory (one worker).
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


def _looks_like_streeteasy_capture(data: dict) -> bool:
    """Shape guard for the open endpoint: a plausible StreetEasy capture is a
    streeteasy.com url with non-empty page html. Rejects random junk before ingest."""
    url = (data.get("url") or "").lower()
    html = data.get("html") or ""
    return "streeteasy.com" in url and bool(str(html).strip())


def _apply_capture_cors(response, request, preflight=False):
    origin = request.headers.get("origin")
    if origin in _CAPTURE_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    if preflight:
        # Chrome Private Network Access: let a public page reach this loopback server.
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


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
    ("add", ("/capture", "/search", "/import", "/intake")),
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
        "active_page": "list" if path == "/" else ("map" if path.startswith("/map") else ""),
        "lens_qs": ("?" + qs) if qs else "",
        "tell_from": path,
        "inbox_new": inbox_new,
    }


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


@app.get("/", response_class=HTMLResponse)
def home(request: Request, status: str = "shortlist",
         price_min: Optional[float] = None, price_max: Optional[float] = None,
         beds_min: Optional[float] = None, beds_max: Optional[float] = None,
         area: str = "", q: str = "", no_fee: bool = False, sort: str = "fit",
         verified_only: bool = False, rent_stabilized_only: bool = False,
         max_deposit: Optional[float] = None, hood: list[str] = Query(default=[])):
    r = repo()
    if status == "all":
        statuses = None
    elif status == "rejected":
        statuses = ["rejected"]
    else:  # "shortlist" — everything still in play
        statuses = ["active", "liked", "saved", "undecided"]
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

    # ranked_grouped folds high-confidence duplicates into one primary card (G4);
    # folding runs AFTER filtering, so a filtered-out member is simply absent.
    rows = services.ranked_grouped(r, statuses=statuses, filters=filters or None)
    if sort == "recent":
        rows.sort(key=lambda row: row["listing"].created_at or "", reverse=True)
    elif sort in _SORT_KEYS:
        rows.sort(key=lambda row: _SORT_KEYS[sort]((row["listing"], row["score"])))
    n_dupes = sum(1 for row in rows if row.get("fold")) + sum(
        len(row.get("suggestions") or []) for row in rows)

    return templates.TemplateResponse(request, "listings.html", _ctx(
        request, rows=rows, status=status,
        filters={"price_min": price_min, "price_max": price_max,
                 "beds_min": beds_min, "beds_max": beds_max, "area": area,
                 "q": q, "no_fee": no_fee, "hoods": hoods, "sort": sort,
                 "verified_only": verified_only, "rent_stabilized_only": rent_stabilized_only,
                 "max_deposit": max_deposit},
        facets=r.facets(statuses), sort_labels=_SORT_LABELS, n_dupes=n_dupes,
        settings=r.get_settings(), have_any=r.count_listings() > 0,
        lens_count=len(rows),                        # G6 Places lens toggle: in-view count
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

    groups = []
    for fold in info["folds"]:
        present = [i for i in fold if i in by_id]
        if len(present) < 2:
            continue
        _, conflicts = dedup.union_view([by_id[i] for i in present])
        groups.append({
            "group_id": f"dg-{min(present)}",
            "members": [{"listing": by_id[i], "score": scores.get(i)} for i in present],
            "conflicts": conflicts,
        })

    buckets = {"medium": [], "low": []}
    for a, b, level, reasons in info["suggestions"]:
        if a in by_id and b in by_id:
            buckets.setdefault(level, []).append({
                "a": {"listing": by_id[a], "score": scores.get(a)},
                "b": {"listing": by_id[b], "score": scores.get(b)},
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
    return RedirectResponse(form.get("next") or "/duplicates", status_code=303)


@app.post("/duplicates/merge")
async def dup_merge(request: Request):
    form = await request.form()
    a, b = _int(form.get("a")), _int(form.get("b"))
    if a and b:
        services.dedup_action(repo(), "merge", pair=(a, b))
    return RedirectResponse(form.get("next") or "/duplicates", status_code=303)


@app.post("/duplicates/split")
async def dup_split(request: Request):
    form = await request.form()
    members = [i for i in (_int(x) for x in form.getlist("member")) if i]
    if len(members) >= 2:
        services.dedup_action(repo(), "split", members=members)
    return RedirectResponse(form.get("next") or "/duplicates", status_code=303)


@app.post("/duplicates/confirm")
async def dup_confirm(request: Request):
    form = await request.form()
    members = [i for i in (_int(x) for x in form.getlist("member")) if i]
    if len(members) >= 2:
        services.dedup_action(repo(), "confirm", members=members, note="fold acknowledged")
    return RedirectResponse(form.get("next") or "/duplicates", status_code=303)


# ---------------------------------------------------------------------------
# Map + commute (G5)
# ---------------------------------------------------------------------------
def _map_filters(price_min, price_max, beds_min, beds_max, area, q, no_fee,
                 verified_only, rent_stabilized_only, max_deposit, hood):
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
             price_min: Optional[float] = None, price_max: Optional[float] = None,
             beds_min: Optional[float] = None, beds_max: Optional[float] = None,
             area: str = "", q: str = "", no_fee: bool = False,
             verified_only: bool = False, rent_stabilized_only: bool = False,
             max_deposit: Optional[float] = None, hood: list[str] = Query(default=[])):
    r = repo()
    settings = r.get_settings()
    filters = _map_filters(price_min, price_max, beds_min, beds_max, area, q, no_fee,
                           verified_only, rent_stabilized_only, max_deposit, hood)
    # G6.1 T1: commute mode is user-selectable (transit default). A ?mode= override wins
    # for a one-off view; otherwise the persisted commute_mode setting is used.
    mode = request.query_params.get("mode") or settings.get("commute_mode") or "transit"
    data = services.map_rows(r, statuses=_statuses_for(status), filters=filters or None, mode=mode)
    browser_key = get_secret("gmaps_browser_key", settings)
    # I3 transparency floor for the browser tile channel: one 'map session' log entry
    # when the online tile map actually loads (graft 10, closes the per-tile viewport gap).
    if browser_key and data["online_enabled"] and data["anchor"]:
        from ..models import DecisionLog
        r.log_decision(DecisionLog(
            event_type="outbound_geo",
            summary="Map session opened — online Google tiles active, viewport near the commute anchor.",
            payload={"provider": "google", "endpoint": "tiles",
                     "origin": list(data["anchor"]), "destinations_count": 0},
        ))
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
        # G6 Places lens toggle: the SHARED filtered-set size (mapped + not-mapped),
        # so the count never overstates the map — map.html keeps its own on-map /
        # not-mapped disclosure.
        lens_count=len(data["pins"]) + data["no_coords"],
    ))


@app.get("/api/map-data")
def api_map_data(request: Request, status: str = "shortlist",
                 price_min: Optional[float] = None, price_max: Optional[float] = None,
                 beds_min: Optional[float] = None, beds_max: Optional[float] = None,
                 area: str = "", q: str = "", no_fee: bool = False,
                 verified_only: bool = False, rent_stabilized_only: bool = False,
                 max_deposit: Optional[float] = None, hood: list[str] = Query(default=[])):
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
    return RedirectResponse(form.get("next") or "/map", status_code=303)


@app.post("/map/toggle")
async def map_toggle(request: Request):
    form = await request.form()
    r = repo()
    r.set_setting("map_online_enabled", "on" in form or form.get("map_online_enabled") == "1")
    return RedirectResponse(form.get("next") or "/map", status_code=303)


@app.post("/map/mode")
async def map_mode(request: Request):
    """G6.1 T1: persist the chosen commute mode (transit default). The commute_cache is
    already keyed by mode, so switching just fills a different cache slot."""
    form = await request.form()
    mode = (form.get("mode") or "transit").strip()
    if mode in services.COMMUTE_MODES:
        repo().set_setting("commute_mode", mode)
    return RedirectResponse(form.get("next") or "/map", status_code=303)


# ---------------------------------------------------------------------------
# Listing detail + feedback
# ---------------------------------------------------------------------------
@app.get("/listings/{listing_id}", response_class=HTMLResponse)
def listing_detail(request: Request, listing_id: int, fb: str = ""):
    r = repo()
    listing = r.get_listing(listing_id)
    if listing is None:
        return RedirectResponse("/", status_code=303)
    score = r.latest_score(listing_id)
    return templates.TemplateResponse(request, "listing_detail.html", _ctx(
        request, listing=listing, score=score,
        groups=_breakdown_by_tier(score),
        feedback_history=r.list_feedback(listing_id),
        reject_reason=r.latest_reject_reason(listing_id),
        fb=fb,
    ))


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
    return templates.TemplateResponse(request, "intake.html", _ctx(
        request, listing=Listing(), sources=available_sources(),
        laundry_options=LAUNDRY_OPTIONS, walkup_options=WALKUP_OPTIONS,
        tristate_options=TRISTATE_OPTIONS,
    ))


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
    hub, switchable to local) so it works from any device."""
    settings = repo().get_settings()
    endpoint = settings.get("capture_endpoint") or DEFAULT_CAPTURE_ENDPOINT
    return templates.TemplateResponse(request, "capture.html", _ctx(
        request, bookmarklet=build_bookmarklet(endpoint), capture_endpoint=endpoint,
        default_local=DEFAULT_CAPTURE_ENDPOINT))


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
    # G6.1 T3 zero-login guards for the OPEN endpoint (director chose "fully open"):
    # a generous per-IP rate limit + a shape check, both bounding abuse without auth.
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
    if not _looks_like_streeteasy_capture(data):
        return _apply_capture_cors(
            JSONResponse({"ok": False, "error": "not a StreetEasy capture (need a streeteasy.com url + page html)"},
                         status_code=400), request)
    result = services.ingest_capture(
        repo(), data.get("url", ""), data.get("title", ""),
        data.get("kind", "auto"), data.get("html", ""),
    )
    resp = JSONResponse({
        "ok": True, "added": result["added"], "enriched": result["enriched"],
        "total": result["total"], "parsed": result["parsed"],
    })
    return _apply_capture_cors(resp, request)


@app.options("/capture")
async def capture_preflight(request: Request):
    return _apply_capture_cors(Response(status_code=204), request, preflight=True)


@app.get("/export")
def export_feed(since: int = 0, limit: int = 500):
    """G6.1 T3 sync feed: listings with id > ``since`` (the monotonic cursor), oldest
    first, capped at ``limit``. Only listing data is exported. Consistent with the
    existing no-auth read posture (the whole app is read-open by the director's choice)."""
    r = repo()
    listings = r.list_listings_after(since, min(int(limit or 500), 1000))
    out = [services.export_listing(l) for l in listings]
    max_id = max((l.id for l in listings), default=int(since))
    return JSONResponse({"listings": out, "count": len(out), "max_id": max_id, "since": int(since)})


@app.get("/import", response_class=HTMLResponse)
def import_saved_page(request: Request):
    return templates.TemplateResponse(request, "import.html", _ctx(request))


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
                r.set_setting(key, float(form.get(key)))
            except ValueError:
                pass
    for key in ("commute_anchor", "living_setup", "unit_type", "target_area"):
        if form.get(key) is not None:
            r.set_setting(key, str(form.get(key)).strip())
    r.set_setting("has_guarantor", "has_guarantor" in form)

    from ..models import DecisionLog

    r.log_decision(DecisionLog(
        event_type="preference_edit", summary="Preferences / settings updated by hand.", payload={},
    ))
    services.rescore_all(r, reason="preferences edited")
    return RedirectResponse("/preferences", status_code=303)


# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------
@app.get("/compare", response_class=HTMLResponse)
def compare(request: Request, ids: list[str] = Query(default=[])):
    # The listings form submits repeated ?ids=1&ids=2&ids=3; also accept a single
    # comma-separated value so hand-built /compare?ids=1,2 links keep working.
    r = repo()
    id_list = []
    for chunk in ids:
        for x in str(chunk).split(","):
            if x.strip().isdigit():
                id_list.append(int(x))
    rows = []
    for lid in id_list:
        listing = r.get_listing(lid)
        if listing:
            rows.append({"listing": listing, "score": r.latest_score(lid)})
    return templates.TemplateResponse(request, "compare.html", _ctx(request, rows=rows, ids=ids))


# ---------------------------------------------------------------------------
# Alyssa -> maker feedback channel (G6). The Suggestion path is fully isolated from
# the listing-feedback loop: it never touches feedback_events, scoring or preferences.
# ---------------------------------------------------------------------------
@app.get("/suggestions/new", response_class=HTMLResponse)
def suggestion_new(request: Request, from_: str = Query("/", alias="from"),
                   listing_id: Optional[int] = None):
    """The 'Tell the maker' form. HTMX loads it into the modal; a no-JS click renders
    the same partial wrapped as a full page, so it never breaks or loses context."""
    ctx = _ctx(request, from_path=from_ or "/", listing_id=listing_id, error=None)
    if request.headers.get("hx-request") == "true":
        return templates.TemplateResponse(request, "_suggestion_form.html", ctx)
    return templates.TemplateResponse(request, "suggestion_page.html", ctx)


@app.post("/suggestions", response_class=HTMLResponse)
async def suggestion_create(request: Request):
    form = await request.form()
    body = (form.get("body") or "").strip()
    from_path = (form.get("from_path") or "/").strip() or "/"
    lid = _int(form.get("listing_id"))
    hx = request.headers.get("hx-request") == "true"
    if not body:
        # Do not store an empty note — re-render the form honestly.
        ctx = _ctx(request, from_path=from_path, listing_id=lid,
                   error="Please write a note before sending.")
        tmpl = "_suggestion_form.html" if hx else "suggestion_page.html"
        return templates.TemplateResponse(request, tmpl, ctx)
    context = {"route": from_path}
    if lid:
        context["listing_id"] = lid
    # Stores FIRST, logs, then best-effort emails the maker (dormant by default).
    result = suggestions.submit_suggestion(repo(), body, context=context)
    ctx = _ctx(request, sent=result["suggestion"])
    tmpl = "_suggestion_sent.html" if hx else "suggestion_sent_page.html"
    return templates.TemplateResponse(request, tmpl, ctx)


@app.get("/develop/inbox", response_class=HTMLResponse)
def inbox(request: Request, show: str = "open"):
    """The maker's inbox (under Develop — the system's self-observation area). Single-
    user / no-auth, so Alyssa sees it too: honest — she watches her own notes land and
    change status, confirming nothing was lost."""
    r = repo()
    if show == "archived":
        items = r.list_suggestions("archived")
    elif show == "all":
        items = r.list_suggestions()
    else:                                            # "open" = everything not archived
        items = [s for s in r.list_suggestions() if s.status != "archived"]
    settings = r.get_settings()
    mailer = suggestions.MakerMailer(settings)
    return templates.TemplateResponse(request, "inbox.html", _ctx(
        request, items=items, show=show,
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
    return RedirectResponse(form.get("next") or "/develop/inbox", status_code=303)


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
        recent=recent, total=r.count_listings()))


@app.post("/develop/sync")
async def sync_now(request: Request):
    from ..models import DecisionLog

    form = await request.form()
    r = repo()
    s = r.get_settings()
    hub = (form.get("hub_url") or s.get("sync_hub_url") or "").strip()
    if hub:
        r.set_setting("sync_hub_url", hub)
        try:
            services.pull_sync(r, hub, s.get("last_sync_id", 0) or 0)
        except Exception as exc:                     # never swallow — log the failure honestly (I3)
            r.log_decision(DecisionLog(
                event_type="sync",
                summary=f"Sync from the hub failed: {type(exc).__name__}. Nothing changed locally.",
                payload={"hub": hub, "error": type(exc).__name__},
            ))
    return RedirectResponse("/develop/sync", status_code=303)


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
