"""G13 Top Picks — an honest recommendation ranking over the shrunk (Track-B) fit.

A thin ranking layer: it reads ``score.total`` (the weak-Bayesian-shrunk fit) and NEVER
recomputes it (the pure-shrinkage / vision-not-scored boundary holds). The design (the
tournament's "Confidence-Weighted" winner + grafts):

- **Eligibility gate (I2, before any math):** never recommend a blocked/deal-breaker or
  rejected listing, one where a MUST-have is unmet, or one we know nothing about; and keep
  a "picks" surface to listings that clear a floor.
- **Trust-first order:** ``confidence`` (how many of 9 factors we actually know) is a HARD
  stratum the boost can never cross — a thin 1-of-9 is never lifted above a confident
  6-of-9. Within a stratum, order by the honest shrunk fit.
- **Bounded, transparent behavior boost:** liked/saved + light freshness, capped at 5 pts,
  so it only reshuffles genuine near-ties; shown on the card with its arithmetic.
- **Diversify near-ties:** among indistinguishable fits, spread neighborhood/price/beds so
  the top-N is a browsable cross-section, never 12 near-identical listings.
- **Honesty travels with every pick:** grounded "why" reasons (never invented) rendered
  separately from the always-shown downsides + coverage caveat.
- **G18 — where a reason came from:** a reason read from the listing's description says so
  ("Rent-stabilized (listing says)", "Good natural light (listing says 'bright')"); the caveat
  counts how many known factors came from the description; a pick whose confidence rests on an
  inferred fact says which ("confidence includes an inferred fact: cats, from 'pet friendly'").
  Wording only — the rank, the strata and the fit are untouched.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import services
from .enrichment import evidence as _evidence
from .enrichment.note_evidence import TARGET_LABELS
from .scoring.weighted_rule_scorer import MIN_CONFIDENT

RECOMMEND_FLOOR = 55.0     # a picks surface keeps only fits >= this (the over-budget ~30s land below; still on /listings)
N_DEFAULT = 12
B_MAX = 5.0                # the behavior boost is hard-capped -> only reshuffles near-ties
DIVERSIFY_EPS = 2.0        # spread facets only within this shrunk-fit window (never distorts rank)


def _age_days(first_seen_at):
    if not first_seen_at:
        return None
    try:
        t = datetime.fromisoformat(first_seen_at)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - t).days
    except Exception:
        return None


def _behavior_boost(listing):
    """A bounded, transparent, rule-based boost (NOT a learned brain). Returns (boost, reasons).
    saved > liked (a stronger commitment); freshness is the weakest, labelled tie-nudge."""
    raw, reasons = 0.0, []
    if listing.status == "saved":
        raw += 4.0
        reasons.append("you saved this")
    elif listing.status == "liked":
        raw += 3.0
        reasons.append("you liked this")
    age = _age_days(getattr(listing, "first_seen_at", None))
    if age is not None and age <= 3:
        raw += 2.0
        reasons.append("new this week")
    boost = min(B_MAX, raw)
    return boost, reasons


def _price_bucket(rent):
    if not rent or rent <= 0:
        return "?"
    for hi, name in ((2500, "<2.5k"), (3200, "2.5-3.2k"), (4000, "3.2-4k"), (5000, "4-5k")):
        if rent < hi:
            return name
    return "5k+"


def _beds_bucket(beds):
    try:
        b = int(beds)
    except (TypeError, ValueError):
        return "?"
    return "studio" if b == 0 else ("3+" if b >= 3 else str(b))


def _flags_split(score):
    """(red/warn downside flags, has_unmet_must, has_unverified_dealbreaker)."""
    downs, unmet, db_unknown = [], False, False
    for f in (score.flags if score else []):
        code = f.get("code", "")
        if code.startswith("must_unmet_"):
            unmet = True
        if code.startswith("dealbreaker_unknown_"):
            db_unknown = True                            # a verification note, not a 'downside'
            continue
        if f.get("level") in ("red", "warn"):
            downs.append(f)
    return downs, unmet, db_unknown


def _known_dims(score):
    """The KNOWN must/nice dimensions of a stored breakdown (dicts)."""
    return [d for d in (score.breakdown if score else []) if d.get("tier") in ("must", "nice")
            and d.get("state") not in (None, "unknown")]


def _text_known(listing, score, fields):
    """G18: how many known factors were read from the listing's description, and the inferred
    ones among them ``[(field, label)]`` (D6/D23/D24). ``fields`` maps a preference key to the
    stored fields it reads; without it nothing is counted (the old wording stands)."""
    count, inferred = 0, []
    for d in _known_dims(score) if fields else []:
        evs = [(f, _evidence.evidence(listing, f)) for f in fields.get(d.get("key"), ())]
        text = [(f, e) for f, e in evs if e and e["kind"] == _evidence.TEXT]
        if not text:
            continue
        count += 1
        for f, e in text:
            if e["inferred"]:
                inferred.append((f, e["entry"].get("label") or "inferred"))
    return count, inferred


def _from_text(k):
    return f" ({k} from the listing's description)" if k else ""


def _why_reasons(listing, score, boost_reasons, fields=None):
    """1-2 grounded positive reasons from the SAME breakdown that produced the rank (never
    invented). The honest downsides/caveats are rendered SEPARATELY, never as a 'reason'.
    G18: a reason whose value came from the description / the map / a hand edit says so."""
    reasons = list(boost_reasons)                       # behaviour is the truest reason today
    m = score.metrics if score else {}
    # the stored breakdown is a list of dicts (JSON-deserialized), not DimensionScore objects
    met = [d for d in (score.breakdown if score else []) if d.get("tier") in ("must", "nice")
           and d.get("state") in ("good", "ok") and (d.get("earned") or 0) > 0]
    met.sort(key=lambda d: d.get("earned") or 0, reverse=True)
    if met:
        tags = [t for t in (_evidence.reason_tag(listing, f) for f in (fields or {}).get(met[0].get("key"), ()))
                if t]
        reasons.append(met[0].get("label") + (f" ({tags[0]})" if tags else ""))
    if int(m.get("known_dims", 0)) >= MIN_CONFIDENT:
        k, _inf = _text_known(listing, score, fields)
        reasons.append(f"well-documented — {m.get('known_dims')} of {m.get('active_dims', 9)} factors known"
                       + _from_text(k))
    if not reasons:
        reasons.append("within budget — the one thing we know so far")
    return reasons[:2]


def _inferred_note(m, inferred):
    """G18: when the pick's CONFIDENT tier rests on an inferred fact (without it, it would be
    thin), say which: "confidence includes an inferred fact: cats, from 'pet friendly'"."""
    if m.get("confidence") != "confident" or not inferred \
            or int(m.get("known_dims", 0)) - len(inferred) >= MIN_CONFIDENT:
        return None
    parts = []
    for f, label in inferred:
        how = label[len("inferred "):] if label.startswith("inferred ") else label
        parts.append(f"{TARGET_LABELS.get(f, f.replace('_', ' '))}, {how}")
    noun = "an inferred fact" if len(parts) == 1 else "inferred facts"
    return f"confidence includes {noun}: " + "; ".join(parts)


def _pick_row(listing, score, rank, fields=None):
    m = score.metrics
    boost, boost_reasons = _behavior_boost(listing)
    downs, _unmet, db_unknown = _flags_split(score)
    from_text, inferred = _text_known(listing, score, fields)
    # The coverage caveat is the primary honesty signal (it subsumes "we can't verify the
    # unknown deal-breakers"); the unverified-deal-breaker is a small secondary badge, not the
    # headline — otherwise it repeats on every thin pick and becomes noise.
    caveat = None
    if m.get("confidence") != "confident":
        caveat = (f"Based on {m.get('known_dims')} of {m.get('active_dims', 9)} factors{_from_text(from_text)}"
                  " — more detail sharpens this.")
    return {
        "listing": listing, "score": score, "rank": rank,
        "shrunk_fit": score.total, "known_dims": int(m.get("known_dims", 0)),
        "confidence": m.get("confidence"), "band": m.get("band"),
        "boost": boost, "boost_reasons": boost_reasons,
        "why_reasons": _why_reasons(listing, score, boost_reasons, fields),
        "downsides": downs, "caveat": caveat, "db_unverified": db_unknown,
        "from_text": from_text, "inferred_note": _inferred_note(m, inferred),
        "hood": listing.neighborhood or "?", "price_b": _price_bucket(listing.rent),
        "beds_b": _beds_bucket(listing.bedrooms),
        "url": listing.url or None,
    }


def top_picks(repo, n=N_DEFAULT, sort="smart"):
    """Return ``{picks, excluded, eligible, floor}``. ``sort='fit'`` is the honest pure-fit toggle
    (no diversify nudge); ``'smart'`` is trust-first + diversified near-ties.

    G15.3: the fit-floor counter is ``below_floor`` (was ``over_budget``) — it counts every
    listing whose shrunk fit is under ``RECOMMEND_FLOOR``, for ANY reason. Over-budget places
    are today's usual cause, but the page must not claim a reason the counter doesn't check."""
    pairs = services.ranked(repo, statuses=["active", "liked", "saved", "undecided"])
    # G18: which stored fields each preference reads (for the reasons' source labels).
    fields = {p.key: _evidence.pref_fields(p) for p in repo.list_preferences()}
    excluded = {"blocked": 0, "rejected": 0, "muted": 0, "below_floor": 0, "unmet_must": 0}
    eligible = []
    for listing, score in pairs:
        if score is None or score.blocked:
            excluded["blocked"] += 1 if (score and score.blocked) else 0
            continue
        if listing.status == "rejected":
            excluded["rejected"] += 1
            continue
        m = score.metrics
        if int(m.get("known_dims", 0)) < 1:
            excluded["muted"] += 1
            continue
        if score.total < RECOMMEND_FLOOR:
            excluded["below_floor"] += 1
            continue
        _d, unmet, _dbu = _flags_split(score)
        if unmet:                                       # a failed MUST-have is never a top pick
            excluded["unmet_must"] += 1
            continue
        eligible.append((listing, score))

    # base order: confidence stratum (a HARD guard the boost can never cross) then shrunk fit
    def conf_rank(s):
        return 0 if s.metrics.get("confidence") == "confident" else 1

    eligible.sort(key=lambda ls: (conf_rank(ls[1]), -ls[1].total, -int(ls[1].metrics.get("known_dims", 0)), ls[0].id))
    rows = [_pick_row(l, s, 0, fields) for l, s in eligible]

    if sort != "fit":
        rows = _diversify(rows)
    picks = rows[:n]
    for i, p in enumerate(picks, 1):
        p["rank"] = i
    return {"picks": picks, "excluded": excluded, "eligible": len(rows), "floor": RECOMMEND_FLOOR}


def _diversify(rows):
    """Greedy facet-spread inside each near-tie run (same confidence + shrunk_fit within
    DIVERSIFY_EPS): pick the least-repetitive next card, so equally-strong thin listings show
    variety. Never pulls a weaker/lower-confidence listing above a stronger one."""
    remaining = list(rows)
    out = []
    hood_c, price_c, beds_c = {}, {}, {}
    while remaining:
        lead = remaining[0]
        window = [r for r in remaining
                  if r["confidence"] == lead["confidence"]
                  and (lead["shrunk_fit"] - r["shrunk_fit"]) <= DIVERSIFY_EPS]

        def penalty(r):
            return (3 * hood_c.get(r["hood"], 0) + 2 * price_c.get(r["price_b"], 0)
                    + 1 * beds_c.get(r["beds_b"], 0))

        pick = min(window, key=lambda r: (penalty(r), -r["shrunk_fit"],
                                          -r["known_dims"], r["listing"].id))
        remaining.remove(pick)
        out.append(pick)
        hood_c[pick["hood"]] = hood_c.get(pick["hood"], 0) + 1
        price_c[pick["price_b"]] = price_c.get(pick["price_b"], 0) + 1
        beds_c[pick["beds_b"]] = beds_c.get(pick["beds_b"], 0) + 1
    return out
