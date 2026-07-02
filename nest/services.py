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
