"""Nest v0 scoring engine: a transparent, data-driven weighted rule scorer.

Every preference is a small spec (``Preference.params``) this engine interprets,
so the preference set can grow from the UI without code changes. Nothing here is a
black box — each preference produces exactly one ``DimensionScore`` explaining what
it added and why, and NYC red flags from ``domain.nyc_rules`` are always attached.

Supported ``params`` shapes:
    {"mode": "category", "field": F, "good": [...], "ok": [...]}
    {"mode": "condition", "cond": COND}

Where COND is one of:
    {"kind": "field_true",   "field": F}
    {"kind": "field_false",  "field": F}
    {"kind": "field_equals", "field": F, "value": V}
    {"kind": "field_in",     "field": F, "values": [...]}
    {"kind": "num_lte",      "field": F, "value": V | "value_from": SETTING}
    {"kind": "num_gte",      "field": F, "value": V | "value_from": SETTING}
    {"kind": "rule",         "rule": NAME}        # delegates to domain.nyc_rules

Tier semantics:
    must / nice     -> params describe the DESIRED state; earn a fraction of weight.
    deal_breaker    -> params (condition) describe the BAD state; if present, block.
"""
from __future__ import annotations

from ..domain import nyc_rules
from ..enrichment import evidence as _evidence
from ..enrichment import note_evidence
from ..enrichment import photo_evidence
from ..models import get_field
from .base import DimensionScore, ScoreResult, ScoringEngine
from .registry import register

# G11 honest fit calibration: below this many KNOWN must/nice dimensions, a fit is presented
# muted ("limited info"). The director set K=1 (2026-07-06): mute ONLY when we know NOTHING
# about a place; otherwise show the honest band + an always-visible, inviting coverage caveat
# ("based on N of 9 factors — capture more to sharpen") that carries the honesty. Today's data
# is sparse (~99% of listings know only ~1 factor: within-budget), so the caveat is doing the
# heavy lifting — the real unlock is feeding more signals into coverage (a later generation).
MIN_COVERAGE = 1
# G11 three-tier confidence (tournament winner + head-judge graft): at/above this many known
# dimensions the band is shown FULLY confident; between MIN_COVERAGE and here it is shown as
# THIN (band + a "· thin" qualifier + a dimmed colour + the coverage meter), so the modal
# sparse listing gets an honest, hedged band rather than either a false-confident one or a
# fully muted one. The honest number is identical across tiers — only the confidence cue changes.
MIN_CONFIDENT = 5

# G13 honest recalibration — weak BAYESIAN SHRINKAGE toward a neutral prior (kills the fake
# 100s that G11's raw masking produced when ~99% of listings know only 1 factor). Instead of
# fit = 100·earned/known (so 1-of-1 satisfied read a fake 100), shrink toward the prior p with
# strength m: thin+satisfied reads ~80 ("looks promising but we barely know it"), a thin miss
# reads ~30, nothing-known reads the prior (~60, shown muted), well-documented approaches but
# never REACHES 100 (we can never be 100% certain). Standard technique (a Bayesian average —
# how "5 stars from 1 review" is handled). Named + tunable; m→~3 sharpens thin toward ~60.
SHRINK_PRIOR = 0.60       # p: the fit of a listing we know nothing about
SHRINK_STRENGTH = 1.0     # m: pseudo-count of "average dimensions of doubt" (weak = director's choice)


def shrink_fit(earned, known_possible, known_dims):
    """Weak Bayesian shrinkage toward SHRINK_PRIOR. ``m`` is expressed in DIMENSION units and
    scaled by the average known-dimension weight, so m=1 matches the per-dimension examples even
    when preferences carry different weights. Monotonic in ``earned`` at fixed coverage; a literal
    100 is unreachable; nothing known -> the prior."""
    if known_dims <= 0 or known_possible <= 0:
        return round(100.0 * SHRINK_PRIOR, 1)          # nothing known -> the neutral prior (~60)
    w = known_possible / known_dims                    # average known-dimension weight
    return round(100.0 * (earned + SHRINK_STRENGTH * SHRINK_PRIOR * w)
                 / (known_possible + SHRINK_STRENGTH * w), 1)


def _estimate_basis(listing, field, val):
    """G15.3: when ``field``'s current value is a DERIVED estimate (its provenance under
    attributes['derived'] says estimate=True and still matches the value — a later
    human edit is not an estimate), return the short basis to show in the reason text;
    else None. Presentation only — never changes a point."""
    if not field or val is None:
        return None
    prov = (getattr(listing, "attributes", None) or {}).get("derived")
    entry = prov.get(field) if isinstance(prov, dict) else None
    if not isinstance(entry, dict) or not entry.get("estimate") or entry.get("value") != val:
        return None
    return "est. from station distance" if entry.get("from") == "transit_proximity" else "estimate"


# G18: the stored fields a rule-condition deal-breaker reads (for its evidence and conflicts).
RULE_FIELDS = _evidence.RULE_FIELDS


def _text_conflict_flags(listing):
    """G18 (§3.6): every open conflict between the listing's description and a stored value
    becomes a ZERO-weight ``warn`` flag ``text_conflict_<target>`` (cards and Top Picks list it as
    a downside). Presentation only — never a point, a weight or a block."""
    return [{"level": "warn", "code": note_evidence.CONFLICT_FLAG_PREFIX + c["target"],
             "message": note_evidence.conflict_message(c),
             "verify_hint": "See 'What we read in the description' on the listing page."}
            for c in note_evidence.open_conflicts(getattr(listing, "attributes", None))]


def _photo_conflict_flags(listing):
    """G20 (§3.6): the twin of the above for the photos — ``photo_conflict_<target>`` when the
    photos disagree with the description (the field is left unknown, D6) or with a kept value.
    Zero weight; presentation only."""
    return photo_evidence.photo_conflict_flags(getattr(listing, "attributes", None))


def _dealbreaker_fields(pref):
    cond = (pref.params or {}).get("cond", {})
    return RULE_FIELDS.get(cond.get("rule"), ()) if cond.get("kind") == "rule" else (cond.get("field"),)


def _ambiguous_fields(pref, listing):
    """G18: the plain names of a deal-breaker's fields that an open text conflict left unknown."""
    disputed = {c["target"] for c in note_evidence.open_conflicts(getattr(listing, "attributes", None))}
    return [note_evidence.TARGET_LABELS.get(f, f) for f in _dealbreaker_fields(pref) if f in disputed]


def _photo_disputed_fields(pref, listing):
    """G20 (D6): the plain names of a deal-breaker's fields the photos and the description dispute."""
    disputed = photo_evidence.disputed_fields(getattr(listing, "attributes", None))
    return [note_evidence.TARGET_LABELS.get(f, f) for f in _dealbreaker_fields(pref) if f in disputed]


def confidence_tier(known_dims):
    """muted (we know nothing) / thin (we know a little) / confident (we know a majority)."""
    if known_dims < MIN_COVERAGE:
        return "muted"
    if known_dims >= MIN_CONFIDENT:
        return "confident"
    return "thin"


def fit_band(fit, low_coverage=False):
    """Map an honest fit % to a band LABEL (a word over the number, never a replacement).
    Nothing known -> 'Limited info' (we do not assert a band with zero evidence)."""
    if low_coverage:
        return "Limited info"
    if fit >= 75:
        return "Strong match"
    if fit >= 55:
        return "Good match"
    if fit >= 35:
        return "Fair match"
    return "Weak match"


@register
class WeightedRuleScorer(ScoringEngine):
    name = "weighted_rule_v0"
    version = "weighted_rule_v0"

    # -- public -------------------------------------------------------------
    def score(self, listing, preferences: list, config: dict) -> ScoreResult:
        nyc = nyc_rules.assess_listing(listing, config)
        flags = list(nyc["flags"])          # NYC flags are always surfaced (honesty)
        breakdown: list = []
        earned = 0.0
        possible = 0.0            # all active must/nice weight (kept for the breakdown + provenance)
        known_possible = 0.0      # G11: only the weight of dimensions we actually have DATA for
        known_dims = 0            # G11: how many must/nice dimensions evaluated to a KNOWN result
        active_dims = 0           # G11: how many must/nice dimensions are active (the coverage base)
        blocked = False

        for pref in preferences:
            if not pref.active:
                continue

            if pref.tier == "deal_breaker":
                dim, triggered = self._score_dealbreaker(pref, listing, config)
                breakdown.append(dim)
                if triggered is True:
                    blocked = True
                    flags.append({
                        "level": "red", "code": f"dealbreaker_{pref.key}",
                        "message": f"Deal-breaker present: {pref.label}.",
                        "verify_hint": pref.rationale,
                    })
                elif triggered is None:
                    flags.append({
                        "level": "warn", "code": f"dealbreaker_unknown_{pref.key}",
                        "message": f"Could not verify the '{pref.label}' deal-breaker — data missing.",
                        "verify_hint": "Fill in this field to be sure.",
                    })
                continue

            # must / nice
            state, frac, detail = self._evaluate(pref, listing, config)
            possible += pref.weight
            active_dims += 1
            if frac is None:
                # G11: an UNKNOWN dimension no longer inflates the fit denominator — we
                # measure "of what we know, how well does it fit", not penalize missing data.
                breakdown.append(DimensionScore(
                    pref.key, pref.label, pref.tier, "unknown", 0.0, pref.weight,
                    f"{detail} — no data yet, 0 of {pref.weight:g} pts.",
                ))
                if pref.tier == "must":
                    flags.append({
                        "level": "info", "code": f"must_unknown_{pref.key}",
                        "message": f"Must-have '{pref.label}' is unverified (missing data).",
                        "verify_hint": "",
                    })
            else:
                known_possible += pref.weight        # G11: a known dim IS in the denominator
                known_dims += 1
                pts = round(pref.weight * frac, 2)
                earned += pts
                breakdown.append(DimensionScore(
                    pref.key, pref.label, pref.tier, state, pts, pref.weight,
                    f"{detail} — {pts:g} of {pref.weight:g} pts.",
                ))
                if pref.tier == "must" and frac == 0:
                    flags.append({
                        "level": "warn", "code": f"must_unmet_{pref.key}",
                        "message": f"Must-have not met: {pref.label}.",
                        "verify_hint": pref.rationale,
                    })

        flags.extend(_text_conflict_flags(listing))   # G18: zero-weight, visible (I2)
        flags.extend(_photo_conflict_flags(listing))  # G20: the same, for the photos

        # G11 honest fit: divide by the KNOWN weight, not the full (missing-data-inflated) one.
        # G13: shrink toward the neutral prior instead of the raw known-fraction (no fake 100s).
        fit = shrink_fit(earned, known_possible, known_dims)
        coverage = round(known_dims / active_dims, 3) if active_dims > 0 else 0.0
        low_coverage = known_dims < MIN_COVERAGE
        metrics = {
            "fit": fit,
            "earned": round(earned, 2),
            "possible": round(possible, 2),
            "known_possible": round(known_possible, 2),
            "coverage": coverage,               # known / active dimensions (0..1)
            "known_dims": known_dims,
            "active_dims": active_dims,
            "min_coverage": MIN_COVERAGE,
            "low_coverage": low_coverage,       # nothing known -> present muted, not confident
            "confidence": confidence_tier(known_dims),   # muted | thin | confident
            "band": fit_band(fit, low_coverage),
            "upfront_cost": nyc["upfront_cost"]["total"],
            "upfront_complete": nyc["upfront_cost"]["complete"],
            "upfront_breakdown": nyc["upfront_cost"],
            "lease_cost": nyc["lease_cost"],
            "income": nyc["income"],
            "income_status": nyc["income"]["status"],
            "has_red_flag": nyc["has_red_flag"] or blocked,
        }
        return ScoreResult(
            total=fit, blocked=blocked, breakdown=breakdown,
            flags=flags, metrics=metrics, engine_version=self.version,
        )

    # -- deal-breakers ------------------------------------------------------
    def _score_dealbreaker(self, pref, listing, config):
        cond = pref.params.get("cond", {})
        triggered = self._eval_cond(cond, listing, config)
        # G18 (§3.8): a deal-breaker line cites where its fields came from (the quote, the map,
        # a hand-set value) — "Triggered: … — from the listing text: '6th floor walk up. No
        # elevator.'". Presentation only: the block itself is decided above.
        ev = _evidence.labels_for(listing, _evidence.pref_fields(pref))
        if triggered is True:
            why = pref.rationale or pref.label
            dim = DimensionScore(pref.key, pref.label, pref.tier, "triggered", 0.0, 0.0,
                                 f"Triggered: {why.rstrip('.')} — {ev}" if ev else f"Triggered: {why}.")
        elif triggered is None:
            ambiguous = _ambiguous_fields(pref, listing)
            photo_disputed = _photo_disputed_fields(pref, listing)
            dim = DimensionScore(pref.key, pref.label, pref.tier, "unknown", 0.0, 0.0,
                                 f"The description is ambiguous about {' and '.join(ambiguous)} — see "
                                 "What we read." if ambiguous else
                                 f"The photos and the description disagree about {' and '.join(photo_disputed)}"
                                 " — see What the photos answer." if photo_disputed else
                                 (f"Could not check — data missing ({ev})." if ev else
                                  "Could not check — data missing."))
        else:
            dim = DimensionScore(pref.key, pref.label, pref.tier, "clear", 0.0, 0.0,
                                 f"Clear — not triggered ({ev})." if ev else "Clear — not triggered.")
        return dim, triggered

    # -- must / nice evaluation --------------------------------------------
    def _evaluate(self, pref, listing, config):
        params = pref.params or {}
        mode = params.get("mode", "condition")
        if mode == "category":
            field = params["field"]
            val = get_field(listing, field)
            # G18 (§3.12): where the value came from — laundry showed no provenance before.
            ev = _evidence.evidence_label(listing, field)
            src = f"; {ev}" if ev else ""
            disputed = _evidence.dispute_suffix(listing, (field,))
            if val in (None, "", "unknown"):
                return "unknown", None, f"{field} unknown" + (f" ({ev})" if ev else "") + disputed
            if val in params.get("good", []):
                return "good", 1.0, f"{field}: {val} (great{src})" + disputed
            if val in params.get("ok", []):
                return "ok", 0.5, f"{field}: {val} (acceptable{src})" + disputed
            return "bad", 0.0, f"{field}: {val} (not ideal{src})" + disputed

        # condition mode
        cond = params.get("cond", {})
        res = self._eval_cond(cond, listing, config)
        field = cond.get("field")
        val = get_field(listing, field) if field else None
        tag = f" ({field}={val})" if field else ""
        basis = _estimate_basis(listing, field, val)
        ev = _evidence.evidence_label(listing, field) if field else None
        if basis:
            # G15.3: an estimate says it is one (I2); G18: the map estimate names its station.
            tag = f" ({field}≈{val}, {ev or basis})"
        elif ev:
            tag = f" ({field}={val}, {ev})"          # G18: the listing text / a hand-set value
        disputed = _evidence.dispute_suffix(listing, _evidence.pref_fields(pref))
        if res is None:
            return "unknown", None, f"not enough data to check{tag}{disputed}"
        if res:
            return "good", 1.0, f"met{tag}{disputed}"
        return "bad", 0.0, f"not met{tag}{disputed}"

    # -- condition evaluator (returns True / False / None=unknown) ----------
    def _eval_cond(self, cond: dict, listing, config: dict):
        kind = cond.get("kind")
        if kind is None:
            return None
        if kind == "rule":
            return nyc_rules.check_rule(cond.get("rule"), listing, config)

        field = cond.get("field")
        val = get_field(listing, field) if field else None

        if kind == "field_true":
            return None if val is None else bool(val) is True
        if kind == "field_false":
            return None if val is None else not bool(val)
        if kind == "field_equals":
            return None if val in (None, "", "unknown") else val == cond.get("value")
        if kind == "field_in":
            return None if val in (None, "", "unknown") else val in cond.get("values", [])
        if kind in ("num_lte", "num_gte"):
            if val in (None, ""):
                return None
            threshold = self._resolve_value(cond, config)
            if threshold is None:
                return None
            try:
                v = float(val)
            except (TypeError, ValueError):
                return None
            return v <= float(threshold) if kind == "num_lte" else v >= float(threshold)
        return None

    @staticmethod
    def _resolve_value(cond: dict, config: dict):
        if "value" in cond:
            return cond["value"]
        if "value_from" in cond:
            return config.get(cond["value_from"])
        return None
