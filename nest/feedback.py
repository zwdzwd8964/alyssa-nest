"""The feedback loop — where Nest learns.

When Alyssa reacts to a listing (like / reject / save / undecided, with an optional
one-line reason), that feedback flows back into the preference model:

- ``like``   reinforces the preferences the listing SATISFIES (these matter to her).
- ``reject`` reinforces the preferences the listing FAILS (avoid more of these).
- if her reason names a dimension, that dimension is nudged harder (she said so).

"Names" is decided by a small, explicit keyword list per seeded preference (whole words
only, case-insensitive), never by generic words: until G15.3 the matcher took every label
word as a substring, so "laundry in the building" also credited "Elevator building".

Every nudge is bounded, logged to the decision log (traceable), and followed by a
full re-score so the updated model drives later ranking. One honest caveat: the fit
score is normalized (earned / possible), so liking a listing that already satisfies
*every* preference scales all weights uniformly and won't reorder it — a known trait
of this v0 ranker and a natural candidate for the first evolution round.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable, Optional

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


# What counts as her reason "mentioning" a seeded preference: explicit words and phrases,
# kept short so every credit is explainable (I5). Each inflection is listed on its own (no
# automatic plural: "window" is the bedroom deal-breaker, "windows" is natural light).
# A space or hyphen inside a phrase matches either ("rent stabilized" = "rent-stabilized").
# A word with other everyday meanings is left out, or kept only inside a phrase: a bare
# "fee" is an application, amenity or move-in fee as often as a broker's; "station" is a gas,
# fire or police station as often as the subway's; "pet" is a pet peeve or a pet project;
# "cheap" is cheap finishes as often as a cheap rent. A missed mention only costs the larger
# nudge; a false one writes "(you mentioned it)" in Memory for something she never said (I2).
_SEEDED_TERMS = {
    "no_broker_fee": ("broker", "brokers", "broker fee", "no-fee"),
    "within_budget": ("budget", "budgets", "price", "prices", "priced", "overpriced", "pricey",
                      "expensive", "cheaper", "afford", "affordable", "rent"),
    "laundry": ("laundry", "washer", "washers", "dryer", "dryers", "w/d"),
    "near_subway": ("subway", "subways", "subway station", "train", "trains", "train station",
                    "commute", "commutes", "commuting"),
    "elevator": ("elevator", "elevators", "lift"),
    "dishwasher": ("dishwasher", "dishwashers", "dish washer"),
    "natural_light": ("light", "lighting", "natural lights", "sunny", "sunlight", "bright",
                      "windows"),
    "cat_friendly": ("cat", "cats", "pets", "cat-friendly", "pet-friendly", "pet policy",
                     "pet fee", "pet rent", "pet deposit"),
    "rent_stabilized": ("rent-stabilized", "rent-stabilised", "rent-stabilization",
                        "rent-stabilisation", "stabilized", "stabilised", "stabilization",
                        "stabilisation"),
    # Deal-breakers are gates and are never nudged; listed so a mention is still named right.
    "high_walkup": ("walk-up", "walkup", "stairs"),
    "no_bedroom_window": ("window", "windowless"),
    "ground_floor_busy_street": ("ground floor", "busy street", "street noise"),
}

# Idioms that contain a keyword but name no preference. They take part in the longest-match
# rule below, so the keyword inside them is not a mention: "cat-calling" is not about cats,
# a "lift-and-shift" or "face-lift" renovation is not about an elevator.
_NAMES_NOTHING = ("cat-call", "cat-calls", "cat-called", "cat-calling",
                  "lift-and-shift", "face-lift")

# How much of a reason is kept and read. The field is one line (the form's input carries the
# same limit); the longest reason in production on 2026-09-30 was 96 characters. A longer POST
# is cut at a word boundary with "…" marking the cut, so one request can never make the
# matcher, the store or Memory handle an unbounded text.
REASON_MAX_CHARS = 500

# Words that describe any home or any sentence, never one preference. Only a custom
# (non-seeded) preference falls back to its label words, and these are dropped from them.
_GENERIC_WORDS = frozenset("""
    a an and any are as at be but by can for from has have in into is it its near
    no non not of on or per than that the this to too very with without
    apartment apartments apt building buildings home place places room rooms space unit units
    bad best better big friendly good great less more must nice small
    max min minute minutes walk
""".split())


@lru_cache(maxsize=1024)
def _term_pattern(term: str) -> "re.Pattern":
    """A whole-word, case-insensitive pattern: 'lift' matches 'lift', never 'uplifting'.
    A word ends at anything but an ASCII letter or digit, so an English word written flush
    against Chinese text ("elevator" in a Chinese sentence) is still a whole word."""
    body = r"[\s\-]+".join(re.escape(part) for part in re.split(r"[\s\-]+", term.lower()) if part)
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.IGNORECASE)


def clip_reason(reason: str) -> str:
    """Her reason, trimmed and at most REASON_MAX_CHARS long. A longer text is cut at a word
    boundary (a half word could read as a different one: "catalog" cut to "cat") and ends in
    "…", so what is stored and shown says it was cut (I2)."""
    reason = (reason or "").strip()
    if len(reason) <= REASON_MAX_CHARS:
        return reason
    head = reason[:REASON_MAX_CHARS - 1]
    if re.match(r"[A-Za-z0-9]", reason[len(head)]):        # the cut falls inside a word
        head = re.sub(r"[A-Za-z0-9]+$", "", head) or head
    return head.rstrip() + "…"


def _mention_terms(pref) -> tuple:
    """The words that name this preference: its explicit list if seeded, else the
    distinctive words of its label (letters only, 3+ long, generic words dropped)."""
    seeded = _SEEDED_TERMS.get(pref.key)
    if seeded is not None:
        return seeded
    words = re.findall(r"[^\W\d_]{3,}", (pref.label or "").lower())
    return tuple(dict.fromkeys(w for w in words if w not in _GENERIC_WORDS))


def reason_mentions(reason: str, prefs: Iterable) -> set:
    """The keys of the preferences her reason names. A match inside a longer match belongs
    to the longer phrase: "rent stabilized" names rent stabilization, not the budget,
    although it contains the word "rent"."""
    text = (reason or "").lower()
    if not text.strip():
        return set()
    spans: dict = {}                            # (start, end) -> keys whose term matched there
    for pref in prefs:
        for term in _mention_terms(pref):
            for m in _term_pattern(term).finditer(text):
                spans.setdefault((m.start(), m.end()), set()).add(pref.key)
    for idiom in _NAMES_NOTHING:
        for m in _term_pattern(idiom).finditer(text):
            spans.setdefault((m.start(), m.end()), set())
    # One sweep, left to right and longest first at each start: a span ending no later than
    # the furthest end seen so far lies inside an earlier, longer match and belongs to it.
    # (Sorting keeps this O(n log n); comparing every pair was quadratic in the reason length.)
    mentioned: set = set()
    reach = -1
    for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
        if end <= reach:
            continue
        mentioned |= spans[(start, end)]
        reach = end
    return mentioned


def _reading_trace(listing, pref) -> dict:
    """G18 (§3.12, logging only — learning is unchanged): the value the nudged dimension read
    and where it came from, so a reading later retracted or corrected can be traced to the
    weight changes it took part in ("this reading was used in N weight changes")."""
    from .enrichment import evidence

    fields = evidence.pref_fields(pref)
    if not fields:
        return {}
    field_ = fields[0]
    entry = evidence.current_entry(listing, field_)
    prov = None
    if entry is not None:
        prov = {k: entry.get(k) for k in ("from", "method", "rule", "quote", "inferred", "label",
                                          "text_hash", "at") if entry.get(k) is not None}
    return {"field": field_, "value": evidence.stored(listing, field_), "provenance": prov}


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

    reason = clip_reason(reason)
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
        mentioned = reason_mentions(reason, prefs_by_key.values())

        for dim in score.breakdown:
            pref = prefs_by_key.get(dim.get("key"))
            if pref is None:
                continue
            if pref.tier == "deal_breaker":
                # Deal-breakers are gates, not weighted points — nothing to nudge.
                continue
            satisfied = dim.get("state") in ("good", "ok")
            failed = dim.get("state") in ("bad", "triggered")
            cited = pref.key in mentioned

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
                payload={"pref": pref.key, "old": old_w, "new": new_w, "kind": kind, "cited": cited,
                         **_reading_trace(listing, pref)},
            ))
            changes.append({"pref": pref.label, "old": old_w, "new": new_w, "cited": cited})

    # 3) Re-score everything so the new model actually changes the ranking.
    rescored = services.rescore_all(repo, reason=f"after {kind} feedback")

    return {"status": new_status, "changes": changes, "rescored": rescored}
