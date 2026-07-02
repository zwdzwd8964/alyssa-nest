"""The feedback loop — where Nest learns.

When Alyssa reacts to a listing (like / reject / save / undecided, with an optional
one-line reason), that feedback flows back into the preference model:

- ``like``   reinforces the preferences the listing SATISFIES (these matter to her).
- ``reject`` reinforces the preferences the listing FAILS (avoid more of these).
- if her reason names a dimension, that dimension is nudged harder (she said so).

Every nudge is bounded, logged to the decision log (traceable), and followed by a
full re-score so the updated model drives later ranking. One honest caveat: the fit
score is normalized (earned / possible), so liking a listing that already satisfies
*every* preference scales all weights uniformly and won't reorder it — a known trait
of this v0 ranker and a natural candidate for the first evolution round.
"""
from __future__ import annotations

from typing import Optional

from . import services
from .models import (
    FEEDBACK_KINDS,
    FEEDBACK_TO_STATUS,
    DecisionLog,
    FeedbackEvent,
)
from .repository import Repository

# Bounded multiplicative nudges. Kept gentle so one reaction never dominates.
_LIKE_FACTOR = 1.12
_LIKE_CITED_FACTOR = 1.25
_REJECT_FACTOR = 1.22
_REJECT_CITED_FACTOR = 1.50
_CITED_ONLY_FACTOR = 1.20
_WEIGHT_MIN = 0.5
_WEIGHT_MAX = 12.0


def _reason_mentions(reason_low: str, pref) -> bool:
    """Did her reason text name this preference? Match on label words and key parts."""
    if not reason_low:
        return False
    tokens = set()
    for word in pref.label.lower().replace("/", " ").replace("-", " ").split():
        if len(word) >= 4:
            tokens.add(word)
    for part in pref.key.lower().split("_"):
        if len(part) >= 4:
            tokens.add(part)
    return any(tok in reason_low for tok in tokens)


def apply_feedback(
    repo: Repository,
    listing_id: int,
    kind: str,
    reason: str = "",
    config: Optional[dict] = None,
) -> dict:
    """Record feedback, adjust the preference model, and re-rank. Returns a small
    summary of what changed so the UI can show *why* (transparency)."""
    if kind not in FEEDBACK_KINDS:
        raise ValueError(f"Unknown feedback kind '{kind}'. Expected one of {FEEDBACK_KINDS}.")
    listing = repo.get_listing(listing_id)
    if listing is None:
        raise KeyError(f"No listing with id {listing_id}.")
    if config is None:
        config = services.get_config(repo)

    reason = (reason or "").strip()
    label = listing.title or listing.address or f"listing {listing_id}"

    # 1) Record the raw feedback event and update the listing's status.
    repo.add_feedback(FeedbackEvent(listing_id=listing_id, kind=kind, reason=reason))
    new_status = FEEDBACK_TO_STATUS[kind]
    repo.set_listing_status(listing_id, new_status)
    repo.log_decision(DecisionLog(
        event_type="feedback",
        summary=f"{kind.title()} on '{label}'" + (f": “{reason}”" if reason else "."),
        listing_id=listing_id,
        payload={"kind": kind, "reason": reason, "status": new_status},
    ))

    # 2) Nudge preference weights (only like/reject move the model in v0).
    changes: list = []
    if kind in ("like", "reject"):
        score = repo.latest_score(listing_id) or services.score_and_store(repo, listing, config)
        prefs_by_key = {p.key: p for p in repo.list_preferences()}
        reason_low = reason.lower()

        for dim in score.breakdown:
            pref = prefs_by_key.get(dim.get("key"))
            if pref is None:
                continue
            if pref.tier == "deal_breaker":
                # Deal-breakers are gates, not weighted points — nothing to nudge.
                continue
            satisfied = dim.get("state") in ("good", "ok")
            failed = dim.get("state") in ("bad", "triggered")
            cited = _reason_mentions(reason_low, pref)

            factor = 1.0
            if kind == "like" and satisfied:
                factor = _LIKE_CITED_FACTOR if cited else _LIKE_FACTOR
            elif kind == "reject" and failed:
                factor = _REJECT_CITED_FACTOR if cited else _REJECT_FACTOR
            elif cited:
                factor = _CITED_ONLY_FACTOR

            if factor == 1.0:
                continue
            old_w = pref.weight
            new_w = round(min(max(old_w * factor, _WEIGHT_MIN), _WEIGHT_MAX), 3)
            if new_w == old_w:
                continue
            repo.update_preference_fields(pref.id, weight=new_w)
            note = " (you mentioned it)" if cited else ""
            repo.log_decision(DecisionLog(
                event_type="weight_change",
                summary=f"'{pref.label}' weight {old_w:g} → {new_w:g} after {kind}{note}.",
                listing_id=listing_id,
                payload={"pref": pref.key, "old": old_w, "new": new_w, "kind": kind, "cited": cited},
            ))
            changes.append({"pref": pref.label, "old": old_w, "new": new_w, "cited": cited})

    # 3) Re-score everything so the new model actually changes the ranking.
    rescored = services.rescore_all(repo, reason=f"after {kind} feedback")

    return {"status": new_status, "changes": changes, "rescored": rescored}
