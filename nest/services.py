"""Cross-layer orchestration: scoring + persistence + logging.

Keeps the web layer thin. Anything that touches more than one layer at once
(scoring a listing and saving both the score and a decision-log entry, re-ranking,
re-scoring everything after preferences change) lives here.
"""
from __future__ import annotations

from typing import Optional

from . import scoring
from .config import DEFAULT_ENGINE
from .models import DecisionLog, Listing, Score, utcnow_iso
from .repository import Repository


def get_config(repo: Repository) -> dict:
    """Current editable settings (budget, income, commute anchor, ...)."""
    return repo.get_settings()


def score_and_store(
    repo: Repository,
    listing,
    config: Optional[dict] = None,
    engine_name: Optional[str] = None,
    log: bool = True,
) -> Score:
    """Score a listing with the active engine, persist the score, and (optionally)
    record a decision-log entry so the scoring history stays traceable."""
    if config is None:
        config = get_config(repo)
    engine = scoring.get_engine(engine_name or config.get("engine") or DEFAULT_ENGINE)
    prefs = repo.list_preferences(active_only=True)
    result = engine.score(listing, prefs, config)
    model = result.to_model(listing.id)
    repo.save_score(model)
    if log:
        repo.log_decision(DecisionLog(
            event_type="score",
            summary=f"Scored '{listing.title or listing.address or listing.id}': "
                    f"{model.total} fit{' (blocked by deal-breaker)' if model.blocked else ''}.",
            listing_id=listing.id,
            payload={"total": model.total, "blocked": model.blocked, "engine": model.engine_version},
        ))
    return model


def rescore_all(repo: Repository, reason: str = "rescore") -> int:
    """Re-score every listing (e.g. after preferences or settings change). This is
    what makes feedback and preference edits actually affect later ranking."""
    config = get_config(repo)
    listings = repo.list_listings()
    for listing in listings:
        score_and_store(repo, listing, config=config, log=False)
    repo.log_decision(DecisionLog(
        event_type="score",
        summary=f"Re-scored {len(listings)} listing(s) ({reason}).",
        payload={"count": len(listings), "reason": reason},
    ))
    return len(listings)


def discover_and_stage(repo: Repository, provider_names, criteria: dict) -> dict:
    """Run the chosen discovery providers over the criteria. Structured providers
    (RentCast) get each new stub enriched, saved as an UNVERIFIED listing, and
    scored; lead-only providers (Brave) return URLs to open & capture, never saved.

    Only the generic criteria leave the machine (I3); discovered fee/deposit fields
    stay unset until the user captures the real page (I2)."""
    import dataclasses

    from .enrichment import enrich
    from .sources import get_discovery_source

    settings = repo.get_settings()
    config = get_config(repo)
    valid_fields = {f.name for f in dataclasses.fields(Listing)}
    existing_urls = {l.url for l in repo.list_listings() if l.url}

    summary = {"added": 0, "skipped": 0, "leads": [], "providers": []}
    for name in (provider_names or []):
        try:
            src = get_discovery_source(name)
        except KeyError:
            continue
        if not src.available(settings):
            summary["providers"].append({"name": name, "available": False, "found": 0})
            continue
        stubs = src.discover(criteria, settings)

        if not getattr(src, "saves_listings", True):
            leads = [{"title": s.get("title") or s.get("url"), "url": s.get("url"),
                      "notes": s.get("notes", "")} for s in stubs if s.get("url")]
            summary["leads"].extend(leads)
            summary["providers"].append({"name": name, "available": True,
                                         "found": len(leads), "kind": "leads"})
            continue

        found = 0
        for stub in stubs:
            url = (stub.get("url") or "").strip()
            if url and url in existing_urls:
                summary["skipped"] += 1
                continue
            fields = enrich({k: v for k, v in stub.items() if k in valid_fields})
            listing = Listing(**fields)
            listing.status = "active"
            listing.id = repo.add_listing(listing)
            if url:
                existing_urls.add(url)
            repo.log_decision(DecisionLog(
                event_type="intake",
                summary=f"Discovered '{listing.title or listing.address or url}' via {name} "
                        "(unverified — fees/deposit not yet captured).",
                listing_id=listing.id, payload={"source": name},
            ))
            score_and_store(repo, listing, config=config, log=False)
            summary["added"] += 1
            found += 1
        summary["providers"].append({"name": name, "available": True,
                                     "found": found, "kind": "saved"})
    return summary


_ACTIVE_STATUSES = ["active", "liked", "saved", "undecided"]


def identity_facts(repo: Repository, listings) -> dict:
    """G16: the per-listing facts the dedup ladder reads — the identity layer's unit and
    building, the StreetEasy listing ID, seen times — plus the locality of each listing."""
    from . import normalize

    facts = repo.identity_facts([l.id for l in listings])
    for l in listings:
        f = facts.setdefault(l.id, {})
        f["locality"] = normalize.locality(l.url, l.neighborhood)
    return facts


def recency_key(facts: dict, listing) -> tuple:
    """Newest first sorts by this, descending: last seen, then first seen, then id."""
    f = facts.get(listing.id) or {}
    return (f.get("last_seen") or "", f.get("first_seen") or "", listing.id or 0)


def compute_dedup(repo: Repository) -> dict:
    """Live, pure-local dedup over the active-scope listings (no network). Honors
    Alyssa's dismissed + merged decisions from the append-only decision_log, and
    never pulls a rejected/fossil listing into a fold. G16: judged with each listing's
    identity facts (``facts`` is returned too, for the evidence on the Duplicates page)."""
    from .domain import dedup

    active = repo.list_listings(statuses=_ACTIVE_STATUSES)
    facts = identity_facts(repo, active)
    res = dedup.cluster(active, dismissed_pairs=repo.dismissed_pairs(),
                        confirmed_pairs=repo.confirmed_pairs(), facts=facts)
    return {"active": active, "folds": res["folds"], "suggestions": res["suggestions"],
            "distinct": res.get("distinct", []), "facts": facts}


def ranked_grouped(repo: Repository, statuses=None, filters=None) -> list:
    """Ranked display rows with confidence-gated folding applied AFTER filtering, so
    a filtered-out member is simply absent — never buried. A fold collapses to ONE
    primary row carrying the UNION of members' known fields + any conflicts; every
    member is still individually scored underneath (folding is presentation only)."""
    import copy

    from .domain import dedup

    pairs = ranked(repo, statuses=statuses, filters=filters)
    info = compute_dedup(repo)
    group_of, members_of = {}, {}
    for fold in info["folds"]:
        canonical = min(fold)
        members_of[canonical] = fold
        for lid in fold:
            group_of[lid] = canonical

    sug_map: dict = {}
    for a, b, level, reasons in info["suggestions"]:
        sug_map.setdefault(a, []).append({"other": b, "level": level, "reasons": reasons})
        sug_map.setdefault(b, []).append({"other": a, "level": level, "reasons": reasons})

    pair_by_id = {l.id: (l, s) for l, s in pairs}
    present = set(pair_by_id)
    facts = info.get("facts") or {}
    # G16: a fold is one apartment, so its card is led by the NEWEST listing (its current
    # state) and sits where that listing ranks; older listings are its history.
    lead_of = {}
    for g, fold in members_of.items():
        alive = [pair_by_id[mid][0] for mid in fold if mid in present]
        if alive:
            lead_of[g] = max(alive, key=lambda x: recency_key(facts, x)).id
    rows = []
    for (l, s) in pairs:
        g = group_of.get(l.id)
        if g is None:
            rows.append({"listing": l, "score": s, "fold": None, "suggestions": sug_map.get(l.id, [])})
            continue
        if lead_of.get(g) != l.id:
            continue                                   # the group is emitted at its newest member
        member_ids = [mid for mid in members_of[g] if mid in present]
        if len(member_ids) <= 1:                        # only one survives the filter -> plain card
            rows.append({"listing": l, "score": s, "fold": None, "suggestions": sug_map.get(l.id, [])})
            continue
        member_listings = sorted((pair_by_id[mid][0] for mid in member_ids),
                                 key=lambda x: recency_key(facts, x), reverse=True)
        overlay, conflicts = dedup.union_view(member_listings)
        primary = copy.deepcopy(l)                      # display overlay; underlying row untouched
        for field, val in overlay.items():
            setattr(primary, field, val)
        other = next((ml for ml in member_listings if ml.id != l.id), None)
        reasons = dedup.dup_confidence(l, other, fa=facts.get(l.id),
                                       fb=facts.get(other.id))[1] if other else []
        rows.append({"listing": primary, "score": s, "suggestions": [], "fold": {
            "n": len(member_ids), "group_id": f"dg-{g}", "reasons": reasons, "conflicts": conflicts,
            "members": [{"listing": ml, "score": pair_by_id[ml.id][1]} for ml in member_listings],
        }})
    return rows


def dedup_action(repo: Repository, action: str, pair=None, members=None, note: str = "") -> None:
    """Append a dedup decision to the append-only decision_log (I6): action is
    'dismiss' (a pair), 'merge' (a pair), 'split' (a group's members), or 'confirm'
    (acknowledge a fold). This is the AUTHORITY; grouping is re-derived from it."""
    payload = {"action": action}
    if pair:
        payload["pair"] = sorted(int(x) for x in pair)
    if members:
        payload["members"] = sorted(int(x) for x in members)
    repo.log_decision(DecisionLog(
        event_type="dedup",
        summary=f"Dedup {action}" + (f" — {note}" if note else ""),
        payload=payload,
    ))


def _known(field: str, val) -> bool:
    """Is this value a *known* value (not the unknown sentinel for its kind)?
    Used by capture enrichment so a detail page fills a stub's unknowns without
    ever overwriting an already-known value (I2)."""
    if val is None:
        return False
    if field in ("laundry", "walkup_or_elevator"):
        return str(val) != "unknown"
    if isinstance(val, str):
        return val.strip() != ""
    if field == "rent":
        return val != 0
    return True


def _merge_enrich(existing, new_fields: dict):
    """Fill only currently-UNKNOWN columns of ``existing`` with new known values,
    and merge new attribute keys. Never clobbers a known value. Returns
    (merged_listing, changed).

    G18: a field set by hand (``data_foundation.human_locked``) is never filled or replaced —
    a page value that disagrees is recorded as a suggestion (I7) — and a value only the
    listing text or the map estimate holds is replaced by the page's own known value (the
    source-strength ladder; the weak entry kept flat under ``supersedes``)."""
    import copy

    from . import data_foundation as df

    merged = copy.deepcopy(existing)
    changed = False
    when = utcnow_iso()
    attrs = merged.attributes
    for field, val in new_fields.items():
        if field == "attributes":
            for ak, av in (val or {}).items():
                if av is None:
                    continue
                if df.human_locked(attrs, ak):
                    if not df.same_value(attrs.get(ak), av):
                        changed = df.record_suggestion(attrs, ak, attrs.get(ak), av, "page capture",
                                                       when) or changed
                    continue
                if ak not in attrs:
                    attrs[ak] = av
                    changed = True
                elif df.weak_held(attrs, ak, attrs.get(ak)):
                    attrs[ak] = av
                    df.take_over(attrs, ak, av, df.STRUCTURED_SOURCE, when)
                    changed = True
            continue
        if field in ("id", "status", "source", "created_at") or not hasattr(merged, field):
            continue
        cur = getattr(merged, field)
        if df.human_locked(attrs, field):
            if _known(field, val) and not df.same_value(cur, val):
                changed = df.record_suggestion(attrs, field, cur, val, "page capture", when) or changed
            continue
        if _known(field, cur):
            if _known(field, val) and df.weak_held(attrs, field, cur):
                setattr(merged, field, val)   # G18 ladder: a page field outranks the text / map
                df.take_over(attrs, field, val, df.STRUCTURED_SOURCE, when)
                changed = True
            continue                      # already known — never clobber
        if _known(field, val):
            setattr(merged, field, val)
            changed = True
    return merged, changed


def _rent_set_by_detail(repo: Repository, listing) -> bool:
    """Did a DETAIL page set this listing's rent? (G16 source strength: a search card may
    replace a rent only another search card set.) Rows from before G16 carry no
    ``rent_source``; for them a stored detail snapshot is the evidence."""
    src = (listing.attributes or {}).get("rent_source")
    if src:
        return src == "detail"
    conn = repo._conn()
    try:
        return conn.execute("SELECT 1 FROM listing_snapshots WHERE listing_id = ? LIMIT 1",
                            (listing.id,)).fetchone() is not None
    finally:
        conn.close()


def _merge_capture(existing, new_fields: dict, newest_wins: bool, rent_locked: bool):
    """G16 merge of one search-card capture into a stored listing.

    Unknown fields are filled as before (``_merge_enrich``). With ``newest_wins`` the
    newest known RENT replaces the stored one — unless a detail page set it
    (``rent_locked``): a search card is the weaker source and can never override a
    detail value. Physical facts (beds, square feet, baths) are fill-only; a card that
    disagrees with a known one is recorded under ``attributes['conflicts']``, not
    written. Returns ``(merged, changed, changes, conflicts)``."""
    from . import data_foundation

    merged, changed = _merge_enrich(existing, new_fields)
    changes, conflicts = [], []
    when = utcnow_iso()
    new_rent = new_fields.get("rent")
    rent_locked = rent_locked or data_foundation.human_locked(existing.attributes, "rent")
    if newest_wins and not rent_locked and _known("rent", new_rent) and \
            _known("rent", existing.rent) and abs(float(new_rent) - float(existing.rent)) > 0.5:
        merged.rent = float(new_rent)
        changes.append({"field": "rent", "old": existing.rent, "new": float(new_rent)})
        changed = True
    if newest_wins and _known("rent", new_rent) and not rent_locked:
        if merged.attributes.get("rent_source") != "search":
            merged.attributes["rent_source"] = "search"
            changed = True
    for field in ("bedrooms", "sqft"):
        cur, new = getattr(existing, field, None), new_fields.get(field)
        if cur and new is not None and float(cur) != float(new):
            conflicts.append({"field": field, "kept": cur, "seen": new, "seen_at": when,
                              "page_kind": "search"})
    from .domain.dedup import full_baths_differ

    cur_b = (existing.attributes or {}).get("baths")
    new_b = (new_fields.get("attributes") or {}).get("baths")
    if full_baths_differ(cur_b, new_b):
        conflicts.append({"field": "baths", "kept": cur_b, "seen": new_b, "seen_at": when,
                          "page_kind": "search"})
    if data_foundation.record_conflicts(merged.attributes, conflicts):
        changed = True
    return merged, changed, changes, conflicts


def apply_evidence(repo: Repository, listing_id, config=None, derive=True, rescore=True,
                   log=True) -> dict:
    """G18: the $0 evidence pass (``data_foundation.apply_listing_evidence``: the amenity /
    station derivation, the map estimate, the rules on the recorded text) for ONE stored
    listing on a path with no description in hand — a search-card capture, a hub pull. Its own
    committed connection; rescores that listing when anything changed. NEVER raises: a failure
    is logged and the capture or pull goes on (the next pass retries)."""
    import logging

    from . import data_foundation

    try:
        conn = repo._conn()
        try:
            res = data_foundation.apply_listing_evidence(conn, listing_id, derive=derive, log=log)
            conn.commit()
        finally:
            conn.close()
    except Exception:
        logging.getLogger("nest").exception("G18 evidence pass failed for listing %s", listing_id)
        return {"listing_id": listing_id, "changes": {}, "wrote": False, "error": True}
    if res["wrote"] and rescore:
        listing = repo.get_listing(listing_id)
        if listing is not None:
            score_and_store(repo, listing, config=config, log=False)
    return res


def _record_capture(repo: Repository, listing_id, url, page_kind, observed=None, changes=None):
    """One committed ``data_foundation.record_capture`` (seen times, listing ID, unit link,
    observation row). Its own connection, committed at once, so it never holds a write
    lock while the repository's connections write."""
    from . import data_foundation

    conn = repo._conn()
    try:
        out = data_foundation.record_capture(conn, listing_id, url, page_kind,
                                             observed=observed, changes=changes)
        conn.commit()
        return out
    finally:
        conn.close()


def ingest_capture(repo: Repository, url, title, kind, html) -> dict:
    """Turn a captured StreetEasy page (human-loaded in the user's OWN browser —
    never fetched by code) into Nest listings.

    A SEARCH page yields many candidate stubs (rent/beds/address, fee fields left
    unknown -> they show as 'unverified'); a DETAIL page yields one listing whose
    fee/deposit/stabilization fields ENRICH the matching stub (search -> unverified,
    detail -> verified) without clobbering known values. Every new/updated listing
    is scored. Returns {ok, parsed, added, enriched, total}.

    G16: a stored listing is matched by URL, then by StreetEasy listing ID (one ad under
    another URL shape — the only automatic merge). Market fields take the newest value
    by source strength (a detail page over a search card); physical facts stay fill-only
    with conflicts recorded. EVERY capture — search cards included — stamps seen times,
    links the listing to a unit and writes an observation row."""
    import dataclasses

    from . import normalize
    from .sources.streeteasy import parse_and_map

    config = get_config(repo)
    valid = {f.name for f in dataclasses.fields(Listing)}
    parsed = parse_and_map(html or "", url or "", kind or "auto")

    from .sources.se_parser import is_search_url

    # A detail page is parsed once by the grounded detail parser up front: its StreetEasy
    # listing ID decides whether the page's own row already exists under another URL.
    detail_page = _is_detail_capture(kind, url, html)
    clean_url = (url or "").split("?")[0]
    pre, page_urls, page_se_id = None, {clean_url}, None
    if detail_page:
        from .sources import se_detail
        pre = se_detail.parse_detail(html or "", url or "")
        if pre.get("url"):
            page_urls.add(pre["url"])
        page_se_id = normalize.se_listing_id(pre.get("url") or clean_url,
                                             {"listing_id": pre.get("listing_id")})

    added = enriched = 0
    own_id = None
    for fields in parsed:
        u = (fields.get("url") or "").strip()
        if is_search_url(u):
            continue                  # G15.3: a search page's own address is never a place (I2)
        own = detail_page and u.split("?")[0] in page_urls
        se_id = page_se_id if own else normalize.se_listing_id(u, fields.get("attributes"))
        existing = repo.get_listing_by_url(u) if u else None
        if existing is None and se_id:
            existing = repo.get_listing_by_se_id(se_id)
        if existing is not None:
            # The detail page's own row is merged fill-only here; the grounded detail pass
            # below applies newest-wins with detail strength.
            # A rent a person entered (manual / paste source) is never replaced by a card.
            locked = (not own) and (existing.source != "streeteasy"
                                    or _rent_set_by_detail(repo, existing))
            merged, changed, changes, _ = _merge_capture(
                existing, fields, newest_wins=not own, rent_locked=locked)
            if changed:
                repo.update_listing(merged, write_status=False)   # a capture never moves the status
                score_and_store(repo, merged, config=config, log=False)
                enriched += 1
            lid, held = existing.id, merged.rent
        else:
            listing = Listing(**{k: v for k, v in fields.items() if k in valid})
            listing.status = "active"
            if not own and _known("rent", listing.rent):
                listing.attributes = dict(listing.attributes or {}, rent_source="search")
            listing.id = repo.add_listing(listing)
            repo.log_decision(DecisionLog(
                event_type="intake",
                summary=f"Captured '{listing.title or listing.address or u}' from StreetEasy "
                        f"({kind or 'auto'} page, human-loaded).",
                listing_id=listing.id, payload={"source": "streeteasy", "kind": kind},
            ))
            score_and_store(repo, listing, config=config, log=False)
            added += 1
            lid, changes, held = listing.id, [], listing.rent
        if own:
            own_id = lid               # recorded by the detail pass below
            continue
        # The observation's rent is the rent the listing HOLDS now (what a person is shown);
        # a card price that was not applied (a detail page or a person set the rent) is kept
        # beside it as ``seen_rent``, never shown as the current rent (I2).
        observed = {"rent": held, "is_no_fee": fields.get("is_no_fee")}
        seen = fields.get("rent")
        if _known("rent", seen) and _known("rent", held) and abs(float(seen) - float(held)) > 0.5:
            observed["seen_rent"] = seen
        _record_capture(repo, lid, u, "search", observed=observed, changes=changes)
        # G18 (§3.1): now that the card is linked to its unit and building, derive what the store
        # already holds (that building's StreetEasy station rows), estimate the subway walk from
        # the map, and re-read any recorded description (a new rent recomputes a deposit stated
        # in months) — $0, no LLM; that listing is rescored when anything changed.
        apply_evidence(repo, lid, config=config)

    # G9 (§3): a DETAIL capture ALSO writes an immutable snapshot and seeds the rich
    # RSC/ld+json blocks (property-history / transit / media) + fills any grounded
    # NULLs the search-shaped mapper leaves behind — closing the main-path raw-discard
    # gap. G16: as a live capture it also applies newest-wins with detail strength and
    # records the capture (seen times, unit link, observation).
    snapshot = None
    if detail_page:
        from . import data_foundation
        conn = repo._conn()
        try:
            res = data_foundation.ingest_detail(conn, url, html, listing_id=own_id,
                                                parsed=pre, live=True)
            conn.commit()
            snapshot = res.get("snapshot")
        finally:
            conn.close()
        relisting = repo.get_listing(res["listing_id"])
        if relisting is not None:
            score_and_store(repo, relisting, config=config, log=False)
        # G18 (§3.11): only a LIVE detail capture asks for an LLM reading of the description it
        # just recorded — marked 'owed' in the row's own committed write, after the commit
        # above — then a NON-blocking start of the background note job (it never waits on the
        # dataset lock; busy or a dataset change leave the row owed). Never raises.
        from .enrichment import note_jobs
        note_jobs.after_live_capture(repo, res["listing_id"], (pre or {}).get("description"))

    return {"ok": True, "parsed": len(parsed), "added": added,
            "enriched": enriched, "total": repo.count_listings(), "snapshot": snapshot}


def _is_detail_capture(kind, url, html) -> bool:
    """A capture is a DETAIL page when its URL is a building/unit or /rental link.

    The URL gate is authoritative and takes precedence over ``kind``: the G9 parser
    tournament verified that StreetEasy detail pages can arrive tagged ``kind='search'``,
    so trusting ``kind`` alone would silently drop real detail captures. An explicit
    ``kind='detail'`` still forces the detail path (for synthetic/legacy captures) — but never
    for a StreetEasy search address (G15.3: that page lists places; it is not one)."""
    import re

    from .sources.se_parser import is_search_url

    if is_search_url(url):
        return False
    if re.search(r"/building/[^/?#]+/[^/?#]+|/rental/\d+", (url or "").split("?")[0]):
        return True
    return (kind or "").lower() == "detail"


# ---------------------------------------------------------------------------
# G5 — commute + map orchestration (online routing primary, subway fallback)
# ---------------------------------------------------------------------------
_STATE_ORDER = {"blocked": 3, "unverified": 2, "verified": 1, "none": 0}


def listing_coord(listing):
    """Where a listing is, the ONE rule /map and the listing page share (G19 Q5): the listing's
    own ``attributes`` lat/lng as a ``(lat, lng)`` float pair, or None. No building fallback, no
    geocoding — a place without coordinates gets no pin, never an invented position (I2)."""
    a = listing.attributes or {}
    lat, lng = a.get("lat"), a.get("lng")
    if lat is None or lng is None:
        return None
    try:
        return (float(lat), float(lng))
    except (TypeError, ValueError):
        return None


_listing_coord = listing_coord          # the G5 name, kept for map_rows / commute_for_rows


def anchor_coords(settings):
    lat, lng = settings.get("commute_anchor_lat"), settings.get("commute_anchor_lng")
    if lat is None or lng is None:
        return None
    try:
        return (float(lat), float(lng))
    except (TypeError, ValueError):
        return None


def _anchor_key(coord):
    return f"{round(coord[0], 5)}:{round(coord[1], 5)}" if coord else "none"


# G19 (§3.2): Google's browser map. /map opens it at the commute anchor, else at this centre
# (map.html reads it from the page data, so the logged origin is where the map really opens).
MAP_CENTER = (40.75, -73.98)
GMAPS_SEARCH_URL = "https://www.google.com/maps/search/?api=1&query="
DETAIL_MAP_STATES = ("map", "no_coords", "no_key", "offline")


def map_tiles_on(settings) -> bool:
    """True when the browser may load Google's online tiles: a browser key is set AND the
    online map is switched on. /map and the listing page both obey it (G19 Q7)."""
    from .config import get_secret
    return bool(get_secret("gmaps_browser_key", settings)) and bool(settings.get("map_online_enabled"))


def log_tile_session(repo: Repository, origin, listing_id: Optional[int] = None,
                     where: str = "near the commute anchor") -> int:
    """I3 transparency floor for the browser tile channel: ONE ``outbound_geo`` record per online
    Google map session, written when the tiles really load (/map: as it renders them; the listing
    page: from its beacon, just before it injects the Maps script). ``endpoint`` stays ``tiles``,
    so the routing budget never counts it. ``where`` finishes the summary ("viewport …")."""
    lat, lng = float(origin[0]), float(origin[1])
    return repo.log_decision(DecisionLog(
        event_type="outbound_geo", listing_id=listing_id,
        summary=f"Map session opened — online Google tiles active, viewport {where}.",
        payload={"provider": "google", "endpoint": "tiles", "origin": [lat, lng], "destinations_count": 0},
    ))


def detail_map(settings, listing) -> dict:
    """G19 (§3.2, Q5–Q8): what the listing page's "Where it is" section shows — pure, no network,
    no log. ``state``: ``map`` (coordinates, a browser key and the online map on: the page may load
    tiles), ``no_coords`` (no position — never invented), ``no_key`` or ``offline`` (a plain link
    only). ``key`` is filled only for ``map``. ``gmaps_url`` is a Google Maps search link — by the
    coordinates when known, else by the address (+ neighbourhood); None with neither. A link the
    reader clicks sends nothing by itself, so it is never logged."""
    from urllib.parse import quote_plus

    from .config import get_secret

    settings = settings or {}
    coords = listing_coord(listing)
    address = (listing.address or "").strip()
    hood = (listing.neighborhood or "").strip()
    if coords is not None:
        query = f"{coords[0]},{coords[1]}"
    else:
        query = quote_plus(", ".join(x for x in (address, hood) if x)) if address else ""
    key = get_secret("gmaps_browser_key", settings) or ""
    if coords is None:
        state = "no_coords"
    elif not key:
        state = "no_key"
    elif not settings.get("map_online_enabled"):
        state = "offline"
    else:
        state = "map"
    return {
        "state": state,
        "coords": [coords[0], coords[1]] if coords is not None else None,
        "key": key if state == "map" else "",
        "map_id": settings.get("map_id") or "DEMO_MAP_ID",
        "gmaps_url": (GMAPS_SEARCH_URL + query) if query else None,
        "address": address,
    }


def _honesty_state(listing, score):
    if score and score.blocked:
        return "blocked"
    if getattr(listing, "is_no_fee", None) is None:
        return "unverified"          # decisive fee status unknown (a G4 stub)
    return "verified"


def _worse(a, b):
    return a if _STATE_ORDER.get(a, 0) >= _STATE_ORDER.get(b, 0) else b


def _freshness(created_at):
    from datetime import datetime, timezone
    if not created_at:
        return "today"
    try:
        t = datetime.fromisoformat(created_at)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        days = (datetime.now(timezone.utc) - t).days
    except Exception:
        return "recent"
    return "today" if days <= 0 else ("1d ago" if days == 1 else f"{days}d ago")


def _commute_label(minutes, source, summary, created_at, mode="transit"):
    from .sources.routing import DEPARTURE_LABEL
    if minutes is None:
        return {"minutes": None, "source": source, "label": "—", "detail": summary or ""}
    # The online Google number reflects the requested mode; the offline estimates are
    # inherently a subway/straight-line heuristic, so they stay labelled as such (an
    # honest fallback never claims to be "driving" just because driving was requested).
    src_txt = {"google": f"Google · {mode}", "subway_graph": "estimated · subway",
               "rough": "rough"}.get(source, source)
    fresh = _freshness(created_at)
    stale = source == "google" and fresh not in ("today",)
    return {"minutes": minutes, "source": source, "detail": summary or "", "stale": stale, "mode": mode,
            "label": f"{src_txt} · {minutes} min · {fresh}" + (" (stale)" if stale else ""),
            "departure": DEPARTURE_LABEL if source == "google" else None}


# Travel modes offered to the user; transit is the default and the guaranteed option.
COMMUTE_MODES = ("transit", "driving", "walking")


def commute_status(settings, mode="transit", repo: Optional[Repository] = None) -> str:
    """One honest line for the map panel: is commute the live Google number, and if
    NOT, exactly why it fell back to the offline estimate (never degrade silently)."""
    from .sources import routing
    from .sources.routing import DEPARTURE_LABEL
    anchor = anchor_coords(settings)
    if anchor is None:
        return "Set your commute anchor (work / school) to see commute times."
    if not settings.get("map_online_enabled"):
        return f"Commute is the offline subway estimate — online routing is off. Turn it on for Google {mode} times."
    if not routing.get_provider(settings).available(settings):
        return f"Commute is the offline subway estimate — no routing key set. Add a routing key for live Google {mode} times."
    try:
        capped = routing.budget_reached(repo)
    except Exception:
        capped = False                       # a status line never breaks the map
    if capped:
        return (f"New commute lookups use the offline subway estimate — today's Google routing budget "
                f"({routing.daily_call_cap()} calls) is used up. Live Google {mode} times resume after "
                f"midnight UTC; times already fetched still show.")
    return f"Commute: Google {mode}, {DEPARTURE_LABEL}. Each outbound call is logged."


def commute_for_rows(repo: Repository, rows: list, settings=None, mode="transit") -> list:
    """Attach a labelled commute to each display row. Cache first; then online Google
    routing (logged, I3) for misses when enabled + keyed; else the offline subway
    estimate (graceful degrade). Every number carries its source + freshness (I2).
    The subway derivation is attached beneath a Google number as the I5 explanation."""
    from .domain import subway_graph
    from .sources import routing

    settings = settings if settings is not None else repo.get_settings()
    anchor = anchor_coords(settings)
    akey = _anchor_key(anchor)
    mode = mode if mode in COMMUTE_MODES else "transit"
    provider = routing.get_provider(settings)
    use_online = bool(settings.get("map_online_enabled")) and provider.available(settings) and anchor is not None

    pending = []
    for row in rows:
        coord = _listing_coord(row["listing"])
        if anchor is None or coord is None:
            row["commute"] = _commute_label(None, "none", "anchor or listing not located", None)
            continue
        cached = repo.get_commute(row["listing"].id, akey, mode)
        if cached and cached.get("minutes") is not None:
            row["commute"] = _commute_label(cached["minutes"], cached["source"],
                                            cached["summary"], cached["created_at"], mode)
        else:
            pending.append((row, coord))

    if pending:
        online = {}
        if use_online:
            dests = [(row["listing"].id, coord) for row, coord in pending]
            for (row, _coord), m in zip(pending, provider.matrix(repo, anchor, dests, mode)):
                if m is not None:
                    online[row["listing"].id] = m
        # G15.3: a fallback forced by the daily Google budget is shown but NOT cached, so the
        # anchor gets its live Google number once the budget resets (not a sticky estimate).
        capped = bool(getattr(provider, "budget_hit", False))
        for row, coord in pending:
            est = subway_graph.estimate(anchor, coord)     # always computed → I5 derivation
            if row["listing"].id in online:
                minutes, source, summary = online[row["listing"].id], "google", est["detail"]
            else:
                minutes, source, summary = est["minutes"], est["source"], est["detail"]
            if minutes is not None and not (capped and source != "google"):
                repo.set_commute(row["listing"].id, akey, mode, minutes, source, summary)
            row["commute"] = _commute_label(minutes, source, summary, None, mode)
    return rows


def media_web_src(local_path):
    """A downloaded media file's ``local_path`` -> the ``/media/<name>`` route URL, or
    None if it hasn't been downloaded yet (gen9.1 local-first serving)."""
    import os
    return ("/media/" + os.path.basename(local_path)) if local_path else None


def _attach_pin_photos(repo: Repository, pins, rows, per_limit=8):
    """gen9.1: give each map pin up to ``per_limit`` gallery photos for the popup
    carousel — local-first src + the CDN url as the client-side fallback. A pin with no
    gallery falls back to its single search thumbnail (never invents an image)."""
    if not pins:
        return
    gmap = repo.gallery_photos([p["id"] for p in pins], per_limit=per_limit)
    listings = {row["listing"].id: row["listing"] for row in rows}
    for p in pins:
        photos = [{"local": media_web_src(m["local_path"]), "url": m["source_url"]}
                  for m in (gmap.get(p["id"]) or [])]
        if not photos:
            lst = listings.get(p["id"])
            url = lst.attributes.get("image") if lst else None
            if url:
                photos = [{"local": media_web_src(lst.attributes.get("image_local")), "url": url}]
        p["photos"] = photos


def map_rows(repo: Repository, statuses=None, filters=None, mode="transit") -> dict:
    """Map-ready data: the SAME ranked_grouped rows the list shows (fold-after-filter),
    each with coords + a per-row honesty_state (a fold takes its WORST member's state)
    + a labelled commute. Also the count of listings with no coordinates (never hidden —
    surfaced as a 'not on map' tray)."""
    settings = repo.get_settings()
    mode = mode if mode in COMMUTE_MODES else "transit"
    rows = ranked_grouped(repo, statuses=statuses, filters=filters)
    commute_for_rows(repo, rows, settings, mode)
    pins, no_coords = [], 0
    for row in rows:
        listing, score = row["listing"], row["score"]
        coord = _listing_coord(listing)
        state = _honesty_state(listing, score)
        members = []
        if row.get("fold"):
            for mm in row["fold"]["members"]:
                ms = _honesty_state(mm["listing"], mm["score"])
                members.append({"id": mm["listing"].id, "state": ms})
                state = _worse(state, ms)     # cluster/fold inherits the worst honesty state
        if coord is None:
            no_coords += 1
            continue
        pins.append({
            "id": listing.id, "lat": coord[0], "lng": coord[1],
            "title": listing.title or listing.address or f"listing {listing.id}",
            "rent": listing.rent if (listing.rent and listing.rent > 0) else None,
            "neighborhood": listing.neighborhood or "", "url": listing.url or "",
            "fit": score.total if score else None, "status": listing.status,
            "honesty_state": state, "fold_n": row["fold"]["n"] if row.get("fold") else 0,
            "members": members, "commute": row.get("commute"),
        })
    _attach_pin_photos(repo, pins, rows)     # gen9.1: popup-carousel photos (local-first)
    # Mark the single best-fit pin (highest fit among the non-blocked, un-flagged), so
    # T2's "highlight = best-fit" mirrors the ranking she already trusts. Blocked and
    # unverified pins are never eligible to be the celebrated best pin.
    best = None
    for p in pins:
        if p["honesty_state"] in ("verified", "none") and p["fit"] is not None:
            if best is None or p["fit"] > best["fit"]:
                best = p
    if best is not None:
        best["best"] = True
    return {"pins": pins, "no_coords": no_coords, "anchor": anchor_coords(settings),
            "online_enabled": bool(settings.get("map_online_enabled")),
            "mode": mode, "commute_status": commute_status(settings, mode, repo)}


def ranked(repo: Repository, statuses: Optional[list] = None, filters: Optional[dict] = None) -> list:
    """Return [(listing, latest_score)] ordered for the ranked view: clear
    listings first by fit (desc); deal-breaker-blocked ones last but still shown
    (honesty — we never hide a place, we just rank it low and mark it).

    ``filters`` (price_min/price_max/beds_min/beds_max/area) narrows the LOCAL
    stored listings; it never triggers a network call."""
    if filters:
        listings = repo.query_listings(statuses=statuses, **filters)
    else:
        listings = repo.list_listings(statuses=statuses)
    pairs = [(l, repo.latest_score(l.id)) for l in listings]

    def sort_key(pair):
        _listing, score = pair
        blocked = bool(score and score.blocked)
        total = score.total if score else -1.0
        return (blocked, -total)

    return sorted(pairs, key=sort_key)


# ---------------------------------------------------------------------------
# G6.1 T3 — cross-device sync (Railway hub -> local read-replica pull)
# ---------------------------------------------------------------------------
from dataclasses import fields as _dc_fields          # noqa: E402

_LISTING_FIELDS = {f.name for f in _dc_fields(Listing)}


def export_listing(listing: Listing) -> dict:
    """A JSON-safe dict for the /export feed: every stored field + the id (the sync
    cursor). Only listing data crosses the wire — nothing about scoring/preferences."""
    return {k: getattr(listing, k) for k in _LISTING_FIELDS}


def _has_hub_ref(repo: Repository, hub_ref: str) -> bool:
    conn = repo._conn()
    try:
        return conn.execute("SELECT 1 FROM listings WHERE json_extract(attributes, '$.hub_ref') = ? LIMIT 1",
                            (hub_ref,)).fetchone() is not None
    finally:
        conn.close()


def pull_sync(repo: Repository, hub_url: str, since_id=None, limit: int = 500,
              follow: bool = False, follow_uid=None) -> dict:
    """Pull new listings from the Railway hub's /export and upsert them locally.

    Idempotent by the monotonic export cursor (only ids past ``since_id`` are fetched)
    AND by url (a listing already present locally is skipped, never clobbered — an
    enrichment-preserving choice; url-less rows are added). Advances ``last_sync_id``
    and logs the sync (I3 transparency floor — the outbound pull is auditable). Honors
    G4 dedup on the display layer automatically since rows land through the normal path.
    Raises on a network/parse error; the caller logs the failure honestly.

    G15.3: a hub with NEST_ACCESS_TOKEN set locks /export, so this sends the local
    NEST_HUB_TOKEN (env only, never stored or logged) as X-Nest-Token. A 401 from the hub
    becomes a PermissionError whose message says exactly what to set.

    G17: a dataset created in Nest carries a hub-sync floor (``sync_not_before``): hub rows
    first captured before it are skipped (the cursor still moves past them), so a new dataset
    never fills up with the hub's history. A G17 hub names the dataset it serves; when that
    changes, the pull imports nothing and pauses until a person chooses to follow it
    (``follow=True``). The cursor is kept PER hub dataset (``sync_cursors``), so following
    back to a hub dataset already pulled resumes where it stopped, and a hub row without a
    URL is remembered by its hub id, so a re-pull never duplicates it. ``since_id=None``
    lets the pull choose the cursor."""
    import os
    import urllib.error

    from .sources import _http

    base = (hub_url or "").rstrip("/")
    hub_token = (os.environ.get("NEST_HUB_TOKEN") or "").strip()
    settings = repo.get_settings()
    cursors = dict(settings.get("sync_cursors") or {})
    known = settings.get("sync_hub_dataset_uid")
    paused = settings.get("sync_hub_paused") or {}

    def fetch(since):
        url = f"{base}/export?since={int(since)}&limit={int(limit)}"
        try:
            # With no token the call keeps its pre-G15.3 one-argument shape.
            return (_http.get_json(url, headers={"X-Nest-Token": hub_token}) if hub_token
                    else _http.get_json(url)) or {}
        except urllib.error.HTTPError as exc:
            if exc.code != 401:
                raise
            if hub_token:
                raise PermissionError("the hub rejected NEST_HUB_TOKEN (HTTP 401) — set it to the hub's "
                                      "current NEST_ACCESS_TOKEN and restart this instance.") from None
            raise PermissionError("the hub needs an access token (HTTP 401) — set NEST_HUB_TOKEN on this "
                                  "machine to the hub's NEST_ACCESS_TOKEN and restart this instance.") from None

    def cursor_for(key):
        # key: a hub dataset uid, '' for an unnamed (pre-G17) hub after a named one, None unknown
        if key is not None and key in cursors:
            return int(cursors[key])
        if key is not None and known is not None and key != known:
            return 0                                     # a hub dataset never pulled before
        return int(settings.get("last_sync_id", 0) or 0)

    auto = since_id is None                              # the pull chooses (and may correct) the cursor
    if auto:
        since_id = cursor_for(paused.get("uid") if follow else known)
    def key_of(payload):
        # Once a hub dataset was followed, a hub that stops naming its dataset (a rollback to
        # an older hub) is a change like any other: '' is that unnamed dataset's key.
        d = payload.get("dataset") if isinstance(payload.get("dataset"), dict) else {}
        return d.get("uid") or ("" if known is not None else None)

    data = fetch(since_id)
    hub_ds = data.get("dataset") if isinstance(data.get("dataset"), dict) else None
    uid = (hub_ds or {}).get("uid")
    key = key_of(data)
    if follow and follow_uid is not None and key != follow_uid and key == known:
        follow = False                                   # the hub went back to the dataset followed
    elif follow and follow_uid is not None and key != follow_uid:
        # The hub moved again since the page offered to follow it: pause on what it serves now.
        was = settings.get("sync_hub_dataset_label") or "its earlier dataset"
        now = (hub_ds or {}).get("label") or "an unnamed dataset (older hub)"
        repo.set_setting("sync_hub_paused", {"uid": key, "label": now, "was": was,
                                             "resume": cursors.get(key) if key is not None else None})
        repo.log_decision(DecisionLog(
            event_type="sync",
            summary=(f"Sync paused again: the hub changed to '{now}' before it could be followed, so "
                     "nothing was pulled. Choose 'Follow the hub' on the Sync page to pull it."),
            payload={"hub": base, "since": since_id, "paused": True, "hub_dataset": hub_ds},
        ))
        return {"pulled": 0, "added": 0, "skipped": 0, "max_id": int(since_id), "paused": True}
    if key is not None:
        if known is not None and known != key and not follow:
            was = settings.get("sync_hub_dataset_label") or "its earlier dataset"
            now = (hub_ds or {}).get("label") or "an unnamed dataset (older hub)"
            cursors[known] = int(settings.get("last_sync_id", 0) or 0)
            repo.set_setting("sync_cursors", cursors)
            repo.set_setting("sync_hub_paused", {"uid": key, "label": now, "was": was,
                                                 "resume": cursors.get(key)})
            repo.log_decision(DecisionLog(
                event_type="sync",
                summary=(f"Sync paused: the hub now serves '{now}' (was '{was}'), so nothing was pulled. "
                         "Choose 'Follow the hub' on the Sync page to pull it."),
                payload={"hub": base, "since": since_id, "paused": True, "hub_dataset": hub_ds},
            ))
            return {"pulled": 0, "added": 0, "skipped": 0, "max_id": int(since_id), "paused": True}
        right = cursor_for(key)
        if auto and right != int(since_id):              # the hub moved since the pause: re-ask
            since_id = right
            data = fetch(since_id)
            if key_of(data) != key:
                return {"pulled": 0, "added": 0, "skipped": 0, "max_id": int(since_id), "changed": True}
        if known is not None and known != key:
            cursors[known] = int(settings.get("last_sync_id", 0) or 0)
        repo.set_setting("sync_hub_dataset_uid", key)
        repo.set_setting("sync_hub_dataset_label", (hub_ds or {}).get("label") or "")
    if paused:
        repo.set_setting("sync_hub_paused", None)
    floor = settings.get("sync_not_before") or ""
    listings = data.get("listings") or []
    added = skipped = before_floor = 0
    max_id = int(since_id)
    for rec in listings:
        rid = rec.get("id")
        if isinstance(rid, int) and rid > max_id:
            max_id = rid
        if floor and str(rec.get("created_at") or "") and str(rec.get("created_at")) < floor:
            before_floor += 1                            # hub history from before this dataset
            continue
        clean = {k: v for k, v in rec.items() if k in _LISTING_FIELDS and k != "id"}
        listing = Listing(**clean)
        if listing.url and repo.get_listing_by_url(listing.url) is not None:
            skipped += 1                                 # already have it — no clobber, no dupe
            continue
        hub_ref = f"{uid or 'hub'}:{rid}"
        if not listing.url and _has_hub_ref(repo, hub_ref):
            skipped += 1                                 # a url-less hub row already pulled
            continue
        listing.attributes = dict(listing.attributes or {}, hub_ref=hub_ref)
        # G18: a pulled row is never 'owed' here (only a live capture queues an LLM reading).
        from .enrichment import note_jobs
        listing.attributes = note_jobs.arrived_state(listing.attributes)
        listing.id = None
        listing.status = "active"
        listing.id = repo.add_listing(listing)
        # G18 (§3.1): the rules read a pulled description at once and the map estimates its
        # subway walk ($0); the LLM half reads it only through the maker's button.
        apply_evidence(repo, listing.id, rescore=False)
        listing = repo.get_listing(listing.id) or listing
        score_and_store(repo, listing, log=False)
        added += 1
    repo.set_setting("last_sync_id", max_id)
    if key is not None:
        cursors[key] = max_id
        repo.set_setting("sync_cursors", cursors)
    repo.log_decision(DecisionLog(
        event_type="sync",
        summary=(f"Synced from the hub" + (f" ('{hub_ds.get('label')}')" if hub_ds and hub_ds.get("label") else "")
                 + f" — pulled {len(listings)}, {added} new, {skipped} already present"
                 + (f", {before_floor} from before this dataset began (skipped)" if before_floor else "")
                 + "."),
        payload={"hub": base, "since": since_id, "max_id": max_id, "added": added, "skipped": skipped,
                 "before_floor": before_floor, "followed": bool(follow)},
    ))
    return {"pulled": len(listings), "added": added, "skipped": skipped, "max_id": max_id,
            "before_floor": before_floor}


# ---------------------------------------------------------------------------
# G8 — LLM grounded feature enrichment (cached; the brain's data foundation, §2)
# ---------------------------------------------------------------------------
def _llm_text_hash(text: str) -> str:
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def enrich_listing_llm(repo, listing, settings=None, force=False) -> dict:
    """Extract grounded LLM features for one listing and CACHE them in attributes.

    Cached by a hash of the source text: the LLM runs ONCE per listing and only re-runs
    when the text changes — so ``rescore_all`` makes ZERO LLM calls and scoring stays
    deterministic + free given cached features. Degrades to a no-op without a key. The
    grounded features are stored two ways: an inspectable provenance under
    attributes['llm_features'] (I5 — she can see the quote), and a flat, namespaced
    attributes['llm_<name>'] value that ``get_field`` (+ preference specs) consume — the
    'llm_' prefix keeps LLM-derived signals unmistakably distinct from verified data and
    never clobbers a real column/attribute. Returns {status, extracted}."""
    from .enrichment import llm_features
    from .models import utcnow_iso
    from .sources import llm

    settings = settings if settings is not None else repo.get_settings()
    text = llm_features.source_text(listing)
    if not text:
        return {"status": "no_text", "extracted": 0}
    thash = _llm_text_hash(text)
    if not force and (listing.attributes or {}).get("_llm_text_hash") == thash:
        return {"status": "cached", "extracted": len((listing.attributes or {}).get("llm_features") or {})}
    provider = llm.get_provider(settings)
    if not provider.available(settings):
        return {"status": "dormant", "extracted": 0}          # no key -> no-op (rule scorer stands)

    features = llm_features.extract(provider, repo, listing)   # grounding gate applied inside
    model = settings.get(llm.MODEL_SETTING) or llm.DEFAULT_MODEL
    when = utcnow_iso()
    attrs = dict(listing.attributes or {})
    bundle = {}
    for name, prov in features.items():
        bundle[name] = {**prov, "llm_extracted": True, "model": model, "extracted_at": when}
        attrs[f"llm_{name}"] = prov.get("value")              # namespaced, get_field-consumable
    attrs["llm_features"] = bundle                            # inspectable provenance (I5)
    attrs["_llm_text_hash"] = thash
    listing.attributes = attrs
    repo.update_listing(listing, write_status=False)
    return {"status": "extracted", "extracted": len(features)}


def backfill_llm(repo, settings=None, limit=None) -> dict:
    """Enrich every listing that needs it (never enriched / text changed). Each real LLM
    call is logged (I3); cheap + idempotent thanks to the text-hash cache."""
    settings = settings if settings is not None else repo.get_settings()
    listings = repo.list_listings()
    if limit:
        listings = listings[:limit]
    tally = {"listings": len(listings), "extracted": 0, "cached": 0, "dormant": 0, "no_text": 0, "features": 0}
    for listing in listings:
        res = enrich_listing_llm(repo, listing, settings)
        tally[res["status"]] = tally.get(res["status"], 0) + 1
        if res["status"] == "extracted":
            tally["features"] += res["extracted"]
    return tally


def backfill_rentstab(repo) -> dict:
    """Re-apply the DHCR BUILDING-level rent-stab signal over the stored listings ($0, offline).

    The intake enricher only fires at discovery time, so a corpus captured before the DHCR dataset
    existed carries no signal — this backfills it. Sets ONLY attributes.rentstab_building_signal;
    NEVER the unit-level is_rent_stabilized column the scorer reads (building != unit, I2). No LLM,
    no network, no spend. Idempotent (skips a listing whose signal is already current)."""
    from .enrichment import rentstab

    rentstab.reset_cache()
    tally = {"listings": 0, "matched": 0}
    for listing in repo.list_listings():
        tally["listings"] += 1
        sig = rentstab.signal_for(listing.address)
        if not sig:
            continue
        attrs = dict(listing.attributes or {})
        if attrs.get("rentstab_building_signal") == sig:
            continue
        attrs["rentstab_building_signal"] = sig
        listing.attributes = attrs
        repo.update_listing(listing, write_status=False)
        tally["matched"] += 1
    return tally


# ---------------------------------------------------------------------------
# G15.3 — the one-time startup derivation of scoring signals (never blocks boot)
# ---------------------------------------------------------------------------
# The Human's decision (2026-09-29): take a consistent safety copy of the live database
# BEFORE the one-time migration first changes anything. The copy lands on the data
# volume (config.DATA_DIR respects NEST_DATA_DIR, so on Railway it is /data/backups).
G15_3_BACKUP_LABEL = "g15.3"


def db_backup_label(label: str) -> str:
    """G17: a safety copy of a database other than the original one carries that database's
    id in its file name (``nest.pre-<id>-<label>-...``), so the backups of several datasets
    sharing one folder can never be mistaken for each other. The original keeps the G15.3
    naming exactly."""
    from . import databases
    did = databases.current_id()
    return label if did == databases.MAIN_ID else f"{did}-{label}"
# Free space that must REMAIN after the copy: at least the database's own size (so the
# live DB can still journal a large transaction and grow) and never under 32 MiB. With
# the production numbers (83 MB DB, 345 MB free) the copy needs 166 MB and goes ahead;
# a migration that keeps failing can therefore never fill the volume with retry copies.
BACKUP_MIN_RESERVE = 32 * 1024 * 1024


def backup_database(conn, label: str) -> dict:
    """Write a consistent copy of the database behind ``conn`` to
    ``<DATA_DIR>/backups/nest.pre-<label>-<UTC YYYYmmdd-HHMMSS>.db`` with the SQLite
    online-backup API (a point-in-time snapshot even while the app is live), then verify
    that the copy opens and holds the same number of listings.

    Refuses up front (OSError) when the volume would be left with less free space than
    BACKUP_MIN_RESERVE / the database's own size. A failed or unverifiable copy is
    removed (a half-written file only wastes the space it ran short of) and the error is
    re-raised. Returns {path, bytes, listings, created_at}. Never touches a DB row."""
    import shutil
    import sqlite3
    from datetime import datetime, timezone
    from pathlib import Path

    from . import config

    backups = Path(config.DATA_DIR) / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    dest = backups / f"nest.pre-{label}-{stamp}.db"
    n = 1
    while dest.exists():                              # two starts within the same second
        dest = backups / f"nest.pre-{label}-{stamp}-{n}.db"
        n += 1

    expected = (int(conn.execute("PRAGMA page_size").fetchone()[0])
                * int(conn.execute("PRAGMA page_count").fetchone()[0]))
    free = shutil.disk_usage(str(backups)).free
    reserve = max(expected, BACKUP_MIN_RESERVE)
    if free - expected < reserve:
        raise OSError(f"not enough free space for a safety backup: {free} bytes free, the copy "
                      f"needs {expected} and {reserve} must remain for the live database")
    source_listings = int(conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0])

    target = None
    try:
        target = sqlite3.connect(str(dest))
        conn.backup(target)
        copied = int(target.execute("SELECT COUNT(*) FROM listings").fetchone()[0])
        target.close()
        target = None
        if copied != source_listings:
            raise RuntimeError(f"safety backup mismatch: {copied} of {source_listings} listings copied")
    except BaseException:
        if target is not None:
            try:
                target.close()
            except Exception:
                pass
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    return {"path": str(dest), "bytes": dest.stat().st_size, "listings": source_listings,
            "created_at": now.isoformat(timespec="seconds")}


def _g15_3_needs_backup(conn) -> bool:
    """True only while the one-time migration is still due (no marker) AND there is
    something to protect (the listings table has rows)."""
    from . import data_foundation

    if conn.execute("SELECT 1 FROM settings WHERE key = ?",
                    (data_foundation.G15_3_MARKER,)).fetchone() is not None:
        return False
    return conn.execute("SELECT EXISTS (SELECT 1 FROM listings)").fetchone()[0] == 1


def run_g15_3_startup(repo: Repository) -> dict:
    """Run the marker-gated G15.3 migration (``data_foundation.run_g15_3_migration``)
    and, when it changed anything, re-score every listing so the derived signals take
    effect. Called from the web app's lifespan on every start: after the first run it
    is a cheap no-op (the marker gate). The rescore is tracked by its own pending flag,
    cleared only after it succeeds, so a crash in between retries it on the next start.

    Before the migration's first real run (no marker yet, listings present) a safety copy
    of the live database is taken (``backup_database``); its path and size are recorded
    in the migration's decision_log entry. If that copy fails for ANY reason (disk full,
    permissions, ...) the migration is DEFERRED: nothing is changed on this start, the
    failure is logged, the app starts normally, and the next start retries. Once the
    marker is set no backup is ever taken again.

    NEVER raises — a failure is logged (Python logging + a best-effort decision_log
    'migration' entry, I6) and reported, and the app still starts. A failed migration
    rolled back (data unchanged, retried next start); a failed rescore leaves the
    committed fills in place with the rescore still pending (retried next start)."""
    import logging

    from . import data_foundation

    log = logging.getLogger("nest")
    report: dict = {}
    try:
        conn = repo._conn()
        try:
            backup = None
            if _g15_3_needs_backup(conn):
                try:
                    backup = backup_database(conn, db_backup_label(G15_3_BACKUP_LABEL))
                except Exception as exc:
                    log.exception("G15.3 safety backup failed; the migration is deferred to the next start")
                    try:
                        repo.log_decision(DecisionLog(
                            event_type="migration",
                            summary=("G15.3 migration DEFERRED: the pre-migration safety backup failed, "
                                     f"so nothing was changed — will retry on next start: {exc!r}")[:500],
                            payload={"stage": "backup", "deferred": True, "error": repr(exc)[:500]},
                        ))
                    except Exception:
                        pass
                    return {"deferred": True, "stage": "backup", "error": repr(exc)}
                log.info("G15.3 safety backup written: %s (%s bytes)", backup["path"], backup["bytes"])
            report = data_foundation.run_g15_3_migration(conn, backup=backup)
            if backup:
                report["backup"] = backup
        finally:
            conn.close()
        if repo.get_settings().get(data_foundation.G15_3_RESCORE_PENDING):
            report["rescored"] = rescore_all(repo, reason="G15.3 derived signals")
            repo.set_setting(data_foundation.G15_3_RESCORE_PENDING, False)
        return report
    except Exception as exc:                          # boot must survive a bad migration
        stage = "rescore" if report else "migration (rolled back)"
        log.exception("G15.3 startup %s failed", stage)
        try:
            repo.log_decision(DecisionLog(
                event_type="migration",
                summary=f"G15.3 startup {stage} FAILED — will retry on next start: {exc!r}"[:500],
                payload={"error": repr(exc)[:500], "stage": stage, "partial": report},
            ))
        except Exception:
            pass
        return {"error": repr(exc), "stage": stage, **report}


# ---------------------------------------------------------------------------
# G16 — unit identity (one key per apartment; newest wins; history kept)
# ---------------------------------------------------------------------------
G16_BACKUP_LABEL = "g16"


def _g16_needs_backup(conn) -> bool:
    """True only while the one-time G16 migration is still due AND there are rows."""
    from . import data_foundation

    if conn.execute("SELECT 1 FROM settings WHERE key = ?",
                    (data_foundation.G16_MARKER,)).fetchone() is not None:
        return False
    return conn.execute("SELECT EXISTS (SELECT 1 FROM listings)").fetchone()[0] == 1


def run_g16_startup(repo: Repository) -> dict:
    """Run the marker-gated G16 migration (``data_foundation.run_g16_migration``) on app
    start, the G15.3 way: before its first real run a safety copy of the database is
    written (``backup_database``) and named in the migration's decision_log entry; if the
    copy fails, nothing is changed this start and the next start retries. After the first
    run it is a cheap no-op. NEVER raises: a failure is logged (Python logging + a
    best-effort decision_log 'migration' entry, I6), the transaction rolls back, and the
    app still starts. No rescore: G16 changes identity and history, not score inputs."""
    import logging

    from . import data_foundation

    log = logging.getLogger("nest")
    try:
        conn = repo._conn()
        try:
            backup = None
            if _g16_needs_backup(conn):
                try:
                    backup = backup_database(conn, db_backup_label(G16_BACKUP_LABEL))
                except Exception as exc:
                    log.exception("G16 safety backup failed; the migration is deferred to the next start")
                    try:
                        repo.log_decision(DecisionLog(
                            event_type="migration",
                            summary=("G16 migration DEFERRED: the pre-migration safety backup failed, "
                                     f"so nothing was changed — will retry on next start: {exc!r}")[:500],
                            payload={"stage": "backup", "deferred": True, "error": repr(exc)[:500]},
                        ))
                    except Exception:
                        pass
                    return {"deferred": True, "stage": "backup", "error": repr(exc)}
                log.info("G16 safety backup written: %s (%s bytes)", backup["path"], backup["bytes"])
            report = data_foundation.run_g16_migration(conn, backup=backup)
            if backup:
                report["backup"] = backup
            return report
        finally:
            conn.close()
    except Exception as exc:                          # boot must survive a bad migration
        log.exception("G16 startup migration failed (rolled back)")
        try:
            repo.log_decision(DecisionLog(
                event_type="migration",
                summary=f"G16 startup migration FAILED (rolled back) — will retry on next start: {exc!r}"[:500],
                payload={"error": repr(exc)[:500], "stage": "migration (rolled back)"},
            ))
        except Exception:
            pass
        return {"error": repr(exc), "stage": "migration (rolled back)"}


# ---------------------------------------------------------------------------
# G18 — read the listing (rules + map estimate, $0; never an LLM call at start-up)
# ---------------------------------------------------------------------------
G18_BACKUP_LABEL = "g18"


def _g18_needs_backup(conn) -> bool:
    """True while the one-time G18 pass is due for the CURRENT rules version (a bump re-runs it,
    so it is backed up again) AND there are listings to protect."""
    from . import data_foundation

    if not data_foundation.g18_due(conn):
        return False
    return conn.execute("SELECT EXISTS (SELECT 1 FROM listings)").fetchone()[0] == 1


def run_g18_startup(repo: Repository) -> dict:
    """Run the one-time G18 pass (``data_foundation.run_g18_migration``) on app start and in
    ``databases.prepare``, the G15.3 way. It WAITS (Python logging "G18 waiting for ...", never
    a FAILED entry) until the G15.3 and G16 passes have run, so text never lands before
    amenities. Before its run a verified safety copy is written (``nest.pre-[<id>-]g18-*.db``);
    if the copy fails nothing changes this start (logged) and the next start retries. Then the
    rescore, tracked by ``g18_rescore_pending``. Never calls an LLM. NEVER raises."""
    import logging

    from . import data_foundation

    log = logging.getLogger("nest")
    report: dict = {}
    try:
        conn = repo._conn()
        try:
            if data_foundation.g18_due(conn):
                waiting = data_foundation.g18_waiting(conn)
                if waiting:
                    log.info("G18 waiting for %s: the note-evidence pass runs after them",
                             "/".join(waiting))
                    return {"deferred": True, "waiting": waiting}
            backup = None
            if _g18_needs_backup(conn):
                try:
                    backup = backup_database(conn, db_backup_label(G18_BACKUP_LABEL))
                except Exception as exc:
                    log.exception("G18 safety backup failed; the pass is deferred to the next start")
                    try:
                        repo.log_decision(DecisionLog(
                            event_type="migration",
                            summary=("G18 note evidence DEFERRED: the pre-pass safety backup failed, "
                                     f"so nothing was changed — will retry on next start: {exc!r}")[:500],
                            payload={"stage": "backup", "deferred": True, "error": repr(exc)[:500]},
                        ))
                    except Exception:
                        pass
                    return {"deferred": True, "stage": "backup", "error": repr(exc)}
                log.info("G18 safety backup written: %s (%s bytes)", backup["path"], backup["bytes"])
            report = data_foundation.run_g18_migration(conn, backup=backup)
            if backup:
                report["backup"] = backup
        finally:
            conn.close()
        if repo.get_settings().get(data_foundation.G18_RESCORE_PENDING):
            report["rescored"] = rescore_all(repo, reason="G18 note evidence")
            repo.set_setting(data_foundation.G18_RESCORE_PENDING, False)
        return report
    except Exception as exc:                          # boot must survive a bad pass
        stage = "rescore" if report else "migration (rolled back)"
        log.exception("G18 startup %s failed", stage)
        try:
            repo.log_decision(DecisionLog(
                event_type="migration",
                summary=f"G18 note evidence {stage} FAILED — will retry on next start: {exc!r}"[:500],
                payload={"error": repr(exc)[:500], "stage": stage},
            ))
        except Exception:
            pass
        return {"error": repr(exc), "stage": stage}
