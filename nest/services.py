"""Cross-layer orchestration: scoring + persistence + logging.

Keeps the web layer thin. Anything that touches more than one layer at once
(scoring a listing and saving both the score and a decision-log entry, re-ranking,
re-scoring everything after preferences change) lives here.
"""
from __future__ import annotations

from typing import Optional

from . import scoring
from .config import DEFAULT_ENGINE
from .models import DecisionLog, Listing, Score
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


def compute_dedup(repo: Repository) -> dict:
    """Live, pure-local dedup over the active-scope listings (no network). Honors
    Alyssa's dismissed + merged decisions from the append-only decision_log, and
    never pulls a rejected/fossil listing into a fold."""
    from .domain import dedup

    active = repo.list_listings(statuses=_ACTIVE_STATUSES)
    res = dedup.cluster(active, dismissed_pairs=repo.dismissed_pairs(),
                        confirmed_pairs=repo.confirmed_pairs())
    return {"active": active, "folds": res["folds"], "suggestions": res["suggestions"]}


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
    rows, seen = [], set()
    for (l, s) in pairs:
        g = group_of.get(l.id)
        if g is None:
            rows.append({"listing": l, "score": s, "fold": None, "suggestions": sug_map.get(l.id, [])})
            continue
        if g in seen:
            continue                                   # group already emitted at its best member
        seen.add(g)
        member_ids = [mid for mid in members_of[g] if mid in present]
        if len(member_ids) <= 1:                        # only one survives the filter -> plain card
            rows.append({"listing": l, "score": s, "fold": None, "suggestions": sug_map.get(l.id, [])})
            continue
        member_listings = [pair_by_id[mid][0] for mid in member_ids]
        overlay, conflicts = dedup.union_view(member_listings)
        primary = copy.deepcopy(l)                      # display overlay; underlying row untouched
        for field, val in overlay.items():
            setattr(primary, field, val)
        other = next((ml for ml in member_listings if ml.id != l.id), None)
        reasons = dedup.dup_confidence(l, other)[1] if other else []
        rows.append({"listing": primary, "score": s, "suggestions": [], "fold": {
            "n": len(member_ids), "group_id": f"dg-{g}", "reasons": reasons, "conflicts": conflicts,
            "members": [{"listing": pair_by_id[mid][0], "score": pair_by_id[mid][1]} for mid in member_ids],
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
    (merged_listing, changed)."""
    import copy

    merged = copy.deepcopy(existing)
    changed = False
    for field, val in new_fields.items():
        if field == "attributes":
            for ak, av in (val or {}).items():
                if av is not None and ak not in merged.attributes:
                    merged.attributes[ak] = av
                    changed = True
            continue
        if field in ("id", "status", "source", "created_at") or not hasattr(merged, field):
            continue
        if _known(field, getattr(merged, field)):
            continue                      # already known — never clobber
        if _known(field, val):
            setattr(merged, field, val)
            changed = True
    return merged, changed


def ingest_capture(repo: Repository, url, title, kind, html) -> dict:
    """Turn a captured StreetEasy page (human-loaded in the user's OWN browser —
    never fetched by code) into Nest listings.

    A SEARCH page yields many candidate stubs (rent/beds/address, fee fields left
    unknown -> they show as 'unverified'); a DETAIL page yields one listing whose
    fee/deposit/stabilization fields ENRICH the matching stub (search -> unverified,
    detail -> verified) without clobbering known values. Every new/updated listing
    is scored. Returns {ok, parsed, added, enriched, total}."""
    import dataclasses

    from .sources.streeteasy import parse_and_map

    config = get_config(repo)
    valid = {f.name for f in dataclasses.fields(Listing)}
    parsed = parse_and_map(html or "", url or "", kind or "auto")

    added = enriched = 0
    for fields in parsed:
        u = (fields.get("url") or "").strip()
        existing = repo.get_listing_by_url(u) if u else None
        if existing is not None:
            merged, changed = _merge_enrich(existing, fields)
            if changed:
                repo.update_listing(merged)
                score_and_store(repo, merged, config=config, log=False)
                enriched += 1
            continue
        listing = Listing(**{k: v for k, v in fields.items() if k in valid})
        listing.status = "active"
        listing.id = repo.add_listing(listing)
        repo.log_decision(DecisionLog(
            event_type="intake",
            summary=f"Captured '{listing.title or listing.address or u}' from StreetEasy "
                    f"({kind or 'auto'} page, human-loaded).",
            listing_id=listing.id, payload={"source": "streeteasy", "kind": kind},
        ))
        score_and_store(repo, listing, config=config, log=False)
        added += 1
    return {"ok": True, "parsed": len(parsed), "added": added,
            "enriched": enriched, "total": repo.count_listings()}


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
