"""G8 eval harness — the "measure if it actually helps" seam (North Star §4 dim 2).

Replays each scoring engine over Alyssa's RECORDED reactions (liked / saved vs rejected
fossils) and measures how well its ranking agrees with her choices — chiefly whether it
ranks her likes ABOVE her rejects (pairwise concordance). The honest ``weighted_rule_v0``
baseline is always included. This makes the director's realistic worry ("learning may not
pay off") a measurement, not a hope: a fancier engine that does NOT beat the baseline is
reported as such and does NOT become default (the humility test). This is the seam the
later learning generations (G11-12) reuse.

Deterministic + free given cached features (no LLM calls happen here — scoring reads the
already-extracted features from attributes).
"""
from __future__ import annotations

from ..config import DEFAULT_ENGINE
from .registry import available_engines, get_engine

POSITIVE_STATUSES = ("liked", "saved")
NEGATIVE_STATUSES = ("rejected",)


def _labelled(repo):
    """Her reactions as labels: liked/saved = positive, rejected = negative. Current
    status is the honest latest signal; unlabelled listings are ignored."""
    pos, neg = [], []
    for listing in repo.list_listings():
        if listing.status in POSITIVE_STATUSES:
            pos.append(listing)
        elif listing.status in NEGATIVE_STATUSES:
            neg.append(listing)
    return pos, neg


def evaluate_engine(engine_name, prefs, config, pos, neg) -> dict:
    """Score her positives + negatives with one engine and report the pairwise
    concordance (fraction of positive>negative pairs, ties = 0.5) + how many rejects the
    engine correctly blocks. No LLM calls — scores read cached features."""
    engine = get_engine(engine_name)

    def totals(listings):
        out = []
        for listing in listings:
            r = engine.score(listing, prefs, config)
            out.append((r.total, r.blocked))
        return out

    pos_s, neg_s = totals(pos), totals(neg)
    pairs = len(pos_s) * len(neg_s)
    concordance = None
    if pairs:
        wins = 0.0
        for pt, _ in pos_s:
            for nt, _ in neg_s:
                wins += 1.0 if pt > nt else (0.5 if pt == nt else 0.0)
        concordance = round(wins / pairs, 3)
    return {
        "engine": engine_name,
        "version": getattr(engine, "version", engine_name),
        "n_pos": len(pos), "n_neg": len(neg), "pairs": pairs,
        "concordance": concordance,
        "blocked_neg": sum(1 for _, b in neg_s if b),   # rejects correctly flagged hard-no
        "blocked_pos": sum(1 for _, b in pos_s if b),   # a like she blocked = a bad sign
    }


def _totals(engine_name, prefs, config, listings):
    e = get_engine(engine_name)
    return [e.score(l, prefs, config).total for l in listings]


def _tie_breaking(engine_name, prefs, config, pos, neg, base_pos, base_neg) -> dict:
    """Partition B (§4): among the (liked, rejected) pairs the BASELINE ties (equal total —
    it can't tell them apart), how many does this engine order correctly (liked > rejected)?
    This is where an LLM-augmented engine must earn its keep — the honest lift over the
    baseline's coin-flip. Empty ties (dormant / no soft signal) => nothing to break."""
    cp, cn = _totals(engine_name, prefs, config, pos), _totals(engine_name, prefs, config, neg)
    tie = broke = 0
    for i, bp in enumerate(base_pos):
        for j, bn in enumerate(base_neg):
            if bp == bn:                                  # baseline can't separate this pair
                tie += 1
                if cp[i] > cn[j]:
                    broke += 1
    return {"tie_pairs": tie, "broke_ties": broke}


def replay(repo, engine_names=None) -> dict:
    """Replay all engines (baseline always included) over her fossil record. Reports
    per-engine metrics + partition-B tie-breaking + an honest 'enough data?' verdict."""
    prefs = repo.list_preferences()
    config = repo.get_settings()
    pos, neg = _labelled(repo)
    names = list(engine_names) if engine_names else available_engines()
    if DEFAULT_ENGINE not in names:
        names = [DEFAULT_ENGINE] + names
    rows = [evaluate_engine(n, prefs, config, pos, neg) for n in names]
    base_pos, base_neg = _totals(DEFAULT_ENGINE, prefs, config, pos), _totals(DEFAULT_ENGINE, prefs, config, neg)
    for r in rows:
        if r["engine"] != DEFAULT_ENGINE:
            r.update(_tie_breaking(r["engine"], prefs, config, pos, neg, base_pos, base_neg))
    rows.sort(key=lambda r: (r["concordance"] is None, -(r["concordance"] or 0)))
    enough = len(pos) >= 2 and len(neg) >= 2
    baseline_row = next((r for r in rows if r["engine"] == DEFAULT_ENGINE), None)
    baseline_c = baseline_row["concordance"] if baseline_row else None
    for r in rows:
        # honest verdict per engine vs the baseline (the humility test)
        if not enough or r["concordance"] is None or baseline_c is None:
            r["verdict"] = "insufficient data"
        elif r["engine"] == DEFAULT_ENGINE:
            r["verdict"] = "baseline"
        elif r["concordance"] > baseline_c:
            r["verdict"] = "beats baseline"
        elif r["concordance"] == baseline_c:
            r["verdict"] = "ties baseline"
        else:
            r["verdict"] = "below baseline"
    return {
        "rows": rows, "n_pos": len(pos), "n_neg": len(neg), "baseline": DEFAULT_ENGINE,
        "active": config.get("engine") or DEFAULT_ENGINE, "enough": enough,
        "note": "" if enough else ("Too few labelled reactions yet — like/save and reject a "
                                   "few listings before this comparison means anything (the "
                                   "humility test needs data)."),
    }
