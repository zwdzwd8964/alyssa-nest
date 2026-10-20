"""G8 eval harness — the "measure if it actually helps" seam (North Star §4 dim 2).

Replays each scoring engine over Alyssa's RECORDED reactions (liked / saved vs rejected)
and measures how well it ranks her likes ABOVE her rejects (pairwise concordance). The
honest ``weighted_rule_v0`` baseline is always included. Two strata are reported, because
on THIN captured text most listings carry no grounded cue and the LLM engine can only help
where the text speaks:

- **Stratum A (contentful pairs)** — at least one side carries a DECISIVE grounded soft cue.
  This is the only place an LLM-augmented engine can beat the blind baseline; report its
  concordance AND the baseline's on the same pairs (the lift).
- **Stratum B (silent pairs)** — neither side has a grounded cue. The LLM engine MUST equal
  the baseline exactly here (a regression check on the byte-identical degrade).

Verdict is honest: with too few labelled reactions (or no contentful pairs) it says so and
the engine stays a NON-default fossil — a fancier engine only becomes default if it shows
lift on stratum A (the humility test). No LLM calls happen here — scoring reads cached
features. This is the seam the later learning generations (G11-12) reuse.
"""
from __future__ import annotations

from ..config import DEFAULT_ENGINE
from .lean_minimal_scorer import CONF_GATE, DEFAULT_SOFT_AXES, HIGH, LOW
from .registry import available_engines, get_engine

POSITIVE_STATUSES = ("liked", "saved")
NEGATIVE_STATUSES = ("rejected",)


def _labelled(repo):
    from .. import tidy

    pos, neg = [], []
    listings = repo.list_listings()
    # Tidy: a listing on the Off market shelf keeps the reaction it had before it was moved.
    moved = tidy.last_moves(repo, [l.id for l in listings if l.status in tidy.RETIRED])
    for listing in listings:
        status = listing.status
        if status in tidy.RETIRED:
            mv = moved.get(listing.id) or {}
            status = mv.get("prior_status") if mv.get("action") == "retire" else status
        if status in POSITIVE_STATUSES:
            pos.append(listing)
        elif status in NEGATIVE_STATUSES:
            neg.append(listing)
    return pos, neg


def has_decisive_cue(listing, axes=None) -> bool:
    """True if the listing has a grounded soft feature the engine would score decisively
    (confidence-gated + outside the ambiguous dead-band) — i.e. a 'contentful' listing."""
    feats = (listing.attributes or {}).get("llm_features") or {}
    for name in (axes or DEFAULT_SOFT_AXES):
        prov = feats.get(name)
        if not prov:
            continue
        try:
            v, c = float(prov.get("value")), float(prov.get("confidence"))
        except (TypeError, ValueError):
            continue
        if c >= CONF_GATE and (v >= HIGH or v <= LOW):
            return True
    return False


def _totals(engine_name, prefs, config, listings):
    e = get_engine(engine_name)
    return [e.score(l, prefs, config) for l in listings]


def _concord(pos_r, neg_r, pair_idx=None) -> float:
    """Fraction of (positive, negative) pairs the engine ranks in the right order
    (pos.total > neg.total; ties = 0.5). ``pair_idx`` restricts to a stratum."""
    idx = pair_idx if pair_idx is not None else [(i, j) for i in range(len(pos_r)) for j in range(len(neg_r))]
    if not idx:
        return None
    wins = 0.0
    for i, j in idx:
        pt, nt = pos_r[i].total, neg_r[j].total
        wins += 1.0 if pt > nt else (0.5 if pt == nt else 0.0)
    return round(wins / len(idx), 3)


def replay(repo, engine_names=None) -> dict:
    prefs = repo.list_preferences()
    config = repo.get_settings()
    pos, neg = _labelled(repo)
    names = list(engine_names) if engine_names else available_engines()
    if DEFAULT_ENGINE not in names:
        names = [DEFAULT_ENGINE] + names

    res = {n: {"pos": _totals(n, prefs, config, pos), "neg": _totals(n, prefs, config, neg)} for n in names}
    base = res[DEFAULT_ENGINE]
    pos_cue = [has_decisive_cue(l) for l in pos]
    neg_cue = [has_decisive_cue(l) for l in neg]
    a_idx = [(i, j) for i in range(len(pos)) for j in range(len(neg)) if pos_cue[i] or neg_cue[j]]
    b_idx = [(i, j) for i in range(len(pos)) for j in range(len(neg)) if not (pos_cue[i] or neg_cue[j])]
    enough = len(pos) >= 2 and len(neg) >= 2
    base_a = _concord(base["pos"], base["neg"], a_idx)

    rows = []
    for n in names:
        r = res[n]
        row = {
            "engine": n, "version": getattr(get_engine(n), "version", n),
            "n_pos": len(pos), "n_neg": len(neg), "pairs": len(pos) * len(neg),
            "concordance": _concord(r["pos"], r["neg"]),
            "blocked_neg": sum(1 for s in r["neg"] if s.blocked),
        }
        if n != DEFAULT_ENGINE:
            # silent-listing parity: on a listing with no decisive cue, this engine must
            # equal the baseline exactly (the byte-identical degrade — a regression check).
            silent = [i for i in range(len(pos)) if not pos_cue[i]] + [-(j + 1) for j in range(len(neg)) if not neg_cue[j]]
            parity = all(
                (r["pos"][i].total == base["pos"][i].total) if i >= 0 else (r["neg"][-i - 1].total == base["neg"][-i - 1].total)
                for i in silent
            )
            row.update({
                "stratum_a_pairs": len(a_idx),
                "stratum_a_concord": _concord(r["pos"], r["neg"], a_idx),
                "stratum_a_baseline": base_a,
                "stratum_b_pairs": len(b_idx),
                "stratum_b_parity": parity,
            })
            a_c, a_b = row["stratum_a_concord"], base_a
            if not enough or not a_idx or a_c is None or a_b is None:
                row["verdict"] = "insufficient data"
            elif a_c > a_b:
                row["verdict"] = "lift on contentful pairs"
            elif a_c == a_b:
                row["verdict"] = "ties baseline"
            else:
                row["verdict"] = "below baseline"
        else:
            row["verdict"] = "baseline"
        rows.append(row)

    rows.sort(key=lambda r: (r["concordance"] is None, -(r["concordance"] or 0)))
    return {
        "rows": rows, "n_pos": len(pos), "n_neg": len(neg), "baseline": DEFAULT_ENGINE,
        "active": config.get("engine") or DEFAULT_ENGINE,
        "contentful_pairs": len(a_idx), "silent_pairs": len(b_idx), "enough": enough,
        "note": "" if (enough and a_idx) else (
            "Not enough signal to measure yet — the eval needs several liked AND rejected "
            "listings, and listings whose TEXT carries a cue (most captured rows have none). "
            "Until then the LLM engine honestly ties the baseline and stays non-default."),
    }
