"""Cross-layer orchestration: scoring + persistence + logging.

Keeps the web layer thin. Anything that touches more than one layer at once
(scoring a listing and saving both the score and a decision-log entry, re-ranking,
re-scoring everything after preferences change) lives here.
"""
from __future__ import annotations

from typing import Optional

from . import scoring
from .config import DEFAULT_ENGINE
from .models import DecisionLog, Score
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


def ranked(repo: Repository, statuses: Optional[list] = None) -> list:
    """Return [(listing, latest_score)] ordered for the ranked view: clear
    listings first by fit (desc); deal-breaker-blocked ones last but still shown
    (honesty — we never hide a place, we just rank it low and mark it)."""
    listings = repo.list_listings(statuses=statuses)
    pairs = [(l, repo.latest_score(l.id)) for l in listings]

    def sort_key(pair):
        _listing, score = pair
        blocked = bool(score and score.blocked)
        total = score.total if score else -1.0
        return (blocked, -total)

    return sorted(pairs, key=sort_key)
