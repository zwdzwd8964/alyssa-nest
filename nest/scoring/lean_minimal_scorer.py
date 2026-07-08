"""G8 winner — lean_minimal_v1 ("The Disciplined Control"; the brain, phase 1).

The humility-test winner for sparse, thin listing text. It COMPOSES the honest baseline
(``weighted_rule_v0``) and bolts on only the highest-signal grounded soft axes (light /
quiet / renovated) with maximal discipline, so it can never distort the ranking:

- **I5 — the LLM never touches the total.** The grounded value is collapsed to a BOOLEAN
  bucket (decisive-positive / grounded-negative / abstain) and confidence is used ONLY as a
  binary include gate — NEVER multiplied into points. A mis-calibrated model number can
  toggle a dimension on/off, but can never move the score by a fraction it authored.
  (This is the exact hazard — "scale points by the LLM's confidence" — that sank the
  fancier designs; we reject it deliberately.)
- **Faithful by construction.** There is no free-text LLM channel; every ``detail`` is a
  deterministic template of (state, earned, possible, source_quote). A pre-return check
  (``_faithfulness_violations``) re-asserts polarity + re-verifies each soft quote is a
  real substring of the listing text, failing CLOSED to abstain rather than shipping an
  ungrounded line.
- **Silence is free (robust to thin text).** An absent / low-confidence / ambiguous
  feature ABSTAINS (earned 0, possible 0) — mathematically invisible, so it never penalizes
  silence or dilutes. On the common thin-text listing it is baseline-or-better, provably
  never worse.
- **Continuous degrade.** No key / un-enriched listing → every axis abstains → soft_possible
  0 → the composed baseline result is returned unchanged (byte-identical). score() makes
  ZERO LLM calls (features are cached upstream), so it is deterministic and rescore is free.

The honest accuracy edge is confined to the minority of listings whose text carries a
decisive cue — where it credits a grounded "bright/quiet/renovated" and, crucially, treats
a quote-backed NEGATIVE ("dark", "needs work") as a real miss (possible>0, earned 0), a
separation the blind baseline cannot represent. Grafts folded: explanation_enriched
(faithfulness validator + score-time grounding re-check), evidence_weighted ("confidence is
shown, never spent" + soft_provenance), aspect_card (a fixed, always-rendered comparable
card), dual_channel (a fact-vs-inference metrics ledger — the metric only, not the fusion).
"""
from __future__ import annotations

from ..enrichment.llm_features import is_grounded, source_text
from .base import DimensionScore, ScoreResult
from .registry import register
from .weighted_rule_scorer import (
    MIN_COVERAGE, WeightedRuleScorer, confidence_tier, fit_band, shrink_fit)

DEFAULT_SOFT_AXES = ["natural_light", "quiet", "renovated"]
DEFAULT_SOFT_WEIGHT = 5.0
CONF_GATE = 0.6            # confidence GATE only — never multiplied into points
HIGH = 0.6                 # value >= HIGH -> decisive positive
LOW = 0.4                  # value <= LOW  -> decisive grounded-negative; (LOW, HIGH) = abstain


@register
class LeanMinimalScorer(WeightedRuleScorer):
    name = "lean_minimal_v1"
    version = "lean_minimal_v1"

    def score(self, listing, preferences: list, config: dict) -> ScoreResult:
        # STEP 1 — inherit the baseline byte-for-byte (NYC gates, deal-breakers, tri-state).
        base = super().score(listing, preferences, config)
        base_earned = float(base.metrics.get("earned", 0.0))
        # G11: compose over the KNOWN (masked) denominator, mirroring weighted_rule_v0, so a
        # later engine swap keeps the honest fit consistent.
        base_possible = float(base.metrics.get("known_possible", 0.0))

        axes = config.get("llm_soft_axes") or DEFAULT_SOFT_AXES
        w = float(config.get("llm_soft_weight", DEFAULT_SOFT_WEIGHT))
        text = source_text(listing)
        grounded = (listing.attributes or {}).get("llm_features") or {}

        soft_breakdown, provenance = [], []
        soft_earned = soft_possible = 0.0
        for name in axes:
            prov = grounded.get(name) or {}
            dim, earned, possible = self._soft_dim(name, prov, w, text)
            soft_breakdown.append(dim)
            soft_earned += earned
            soft_possible += possible
            provenance.append({"axis": name, "state": dim.state, "value": prov.get("value"),
                               "confidence": prov.get("confidence"), "source_quote": prov.get("source_quote"),
                               "model": prov.get("model"), "extracted_at": prov.get("extracted_at")})

        # STEP 3 — total from the ACTUAL breakdown sums (reproducible by hand, I5). G13: shrink
        # toward the prior (mirrors weighted_rule_v0). Soft-empty -> reuse base.total for
        # byte-identical parity (base.total is already shrunk).
        total_earned = base_earned + soft_earned
        total_possible = base_possible + soft_possible
        # recompute coverage over base + the DECISIVE soft dimensions (an abstaining soft axis
        # has possible 0 -> 'unknown', not counted); shrinkage needs the known-dim count.
        soft_known = sum(1 for d in soft_breakdown if d.possible > 0)
        known_dims = int(base.metrics.get("known_dims", 0)) + soft_known
        active_dims = int(base.metrics.get("active_dims", 0)) + len(axes)
        if soft_possible == 0:
            total = base.total
        else:
            total = shrink_fit(total_earned, total_possible, known_dims)

        breakdown = list(base.breakdown) + soft_breakdown
        violations = _faithfulness_violations(soft_breakdown, text)
        low_coverage = known_dims < MIN_COVERAGE
        metrics = dict(base.metrics)
        metrics.update({
            "fit": total,
            "known_dims": known_dims, "active_dims": active_dims,
            "coverage": round(known_dims / active_dims, 3) if active_dims > 0 else 0.0,
            "low_coverage": low_coverage, "band": fit_band(total, low_coverage),
            "confidence": confidence_tier(known_dims),
            "soft_earned": round(soft_earned, 2), "soft_possible": round(soft_possible, 2),
            # fact-vs-inference ledger (dual_channel graft — the metric only)
            "fact_subtotal": round(base_earned, 2), "inference_subtotal": round(soft_earned, 2),
            "soft_share": round(soft_possible / total_possible, 3) if total_possible > 0 else 0.0,
            # confidence SHOWN, never spent (evidence_weighted graft)
            "soft_provenance": provenance,
            "faithfulness_violations": len(violations),
        })
        return ScoreResult(total=total, blocked=base.blocked, breakdown=breakdown,
                           flags=base.flags, metrics=metrics, engine_version=self.version)

    def _soft_dim(self, name, prov, w, text):
        """One helper sets state + earned + possible + detail together so they can never
        drift. Confidence is a BINARY GATE only. A grounded quote is re-verified against the
        listing's own text at score time (fail CLOSED to abstain if it is no longer present).
        Returns (DimensionScore, earned, possible)."""
        label = name.replace("_", " ")
        value = prov.get("value")
        conf = prov.get("confidence")
        quote = prov.get("source_quote") or ""
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = None
        gated_out = (
            not prov or value is None or conf is None or float(conf) < CONF_GATE
            or LOW < value < HIGH                                   # ambiguous dead-band
            or (quote and not is_grounded(quote, text))            # stale cache — grounding lost
        )
        if gated_out:
            return (DimensionScore(f"soft_{name}", label, "nice", "unknown", 0.0, 0.0,
                                   "Text is silent on this — abstains, no effect on the score."), 0.0, 0.0)
        if value >= HIGH:                                          # decisive positive
            return (DimensionScore(f"soft_{name}", label, "nice", "good", w, w,
                                   f'Text supports this: "{quote}" — {w:g} of {w:g} pts.'), w, w)
        # value <= LOW — decisive grounded-negative (real miss: earns nothing, expands possible)
        return (DimensionScore(f"soft_{name}", label, "nice", "bad", 0.0, w,
                               f'Text states the opposite: "{quote}" — 0 of {w:g} pts.'), 0.0, w)


def _faithfulness_violations(soft_breakdown, text) -> list:
    """I2/I5 belt-and-suspenders over the SOFT rows (the baseline is already trusted): a
    good/ok line must earn >0; a 'bad' line earns 0 with possible>0; an 'unknown' line
    abstains (earned 0, possible 0); and every scored soft line's quote must be a real
    substring of the listing text. Returns violations (empty == faithful)."""
    v = []
    for d in soft_breakdown:
        if d.state in ("good", "ok") and not d.earned > 0:
            v.append(f"{d.key}: '{d.state}' but earned {d.earned}")
        if d.state == "bad" and not (d.earned == 0 and d.possible > 0):
            v.append(f"{d.key}: 'bad' but earned {d.earned} / possible {d.possible}")
        if d.state == "unknown" and not (d.earned == 0 and d.possible == 0):
            v.append(f"{d.key}: 'unknown' but earned {d.earned} / possible {d.possible}")
        if d.state in ("good", "bad"):
            quote = d.detail.split('"')[1] if '"' in d.detail else ""
            if quote and not is_grounded(quote, text):
                v.append(f"{d.key}: quote not grounded in text")
    return v
