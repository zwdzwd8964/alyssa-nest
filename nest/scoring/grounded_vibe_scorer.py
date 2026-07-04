"""G8 winner — grounded_vibe_v1 (the brain, phase 1).

A transparent, explainable engine that scores the SOFT axes (light / quiet / renovated)
the honest baseline is structurally blind to — qualities that live only in a listing's
prose. It subclasses ``WeightedRuleScorer`` so the baseline is a strict special case, and
holds every immutable constraint by construction:

- **I5 — the LLM NEVER emits the total.** The LLM only wrote {value 0..1, confidence,
  source_quote} at enrichment. Here, a transparent alignment function turns the grounded
  value into points; confidence is a GATE only (never multiplied into a score); every
  point traces to a ``DimensionScore`` and the 0..100 total decomposes line-by-line.
- **I2 — no ungrounded points.** A soft feature is scored only if it is present, meets a
  min-confidence gate, AND its source_quote is re-verified as a real substring of the
  listing text (so a stale cache never earns points). Otherwise it is unknown (0 pts).
- **Faithfulness by construction** (grafted from feature_fusion): every ``detail`` is a
  deterministic template of (state, earned, possible, source_quote) — the engine writes no
  verdict prose the LLM authored; the only LLM text shown is the verbatim quote, presented
  AS the listing's own words. A pre-return check asserts the words cannot contradict the
  numbers.
- **Continuous degrade** (grafted from dual_channel): with no key / no enrichment / stale
  text, the soft channel collapses (soft_possible -> 0), the blend becomes hard-only, and
  the result is BYTE-IDENTICAL to ``weighted_rule_v0`` — a mathematical collapse, not a
  branch. score() makes ZERO LLM calls, so it is deterministic and rescore is free.

Two channels: HARD (the inherited baseline over non-vibe prefs — NYC gates, deal-breakers,
tri-state, flags, all unchanged) + SOFT (mode='vibe' prefs). total = a bounded blend
(1-β)·hard_frac + β·soft_frac with β small (soft can nudge, never dominate hard facts).
"""
from __future__ import annotations

from ..enrichment.llm_features import is_grounded, source_text
from .base import DimensionScore, ScoreResult
from .registry import register
from .weighted_rule_scorer import WeightedRuleScorer

BETA = 0.3                 # soft-channel weight — vibe nudges but never outweighs hard facts
GOOD_AT = 0.75             # alignment thresholds for the explanation state
OK_AT = 0.40


@register
class GroundedVibeScorer(WeightedRuleScorer):
    name = "grounded_vibe_v1"
    version = "grounded_vibe_v1"

    def score(self, listing, preferences: list, config: dict) -> ScoreResult:
        hard_prefs = [p for p in preferences if (p.params or {}).get("mode") != "vibe"]
        soft_prefs = [p for p in preferences if p.active and (p.params or {}).get("mode") == "vibe"]

        # HARD channel = the baseline verbatim (NYC gates, deal-breakers, tri-state, flags).
        hard = super().score(listing, hard_prefs, config)
        hard_earned = float(hard.metrics.get("earned", 0.0))
        hard_possible = float(hard.metrics.get("possible", 0.0))

        # SOFT channel — grounded vibe axes.
        text = source_text(listing)
        grounded = (listing.attributes or {}).get("llm_features") or {}
        soft_breakdown, provenance = [], {}
        soft_earned = soft_possible = 0.0
        covered = 0
        for pref in soft_prefs:
            params = pref.params or {}
            feature = params.get("feature")
            want = float(params.get("want", 1.0))
            min_conf = float(params.get("min_confidence", 0.6))
            prov = grounded.get(feature) if feature else None
            quote = (prov or {}).get("source_quote") or ""
            conf = (prov or {}).get("confidence")
            # GATE (I2): present + confident enough + quote re-verified against current text.
            passed = bool(prov) and conf is not None and float(conf) >= min_conf and is_grounded(quote, text)
            if not passed:
                soft_breakdown.append(DimensionScore(
                    pref.key, pref.label, pref.tier, "unknown", 0.0, 0.0,
                    "No grounded evidence in the listing text — 0 pts (unknown)."))
                continue
            covered += 1
            try:
                value = max(0.0, min(1.0, float(prov.get("value"))))
            except (TypeError, ValueError):
                soft_breakdown.append(DimensionScore(
                    pref.key, pref.label, pref.tier, "unknown", 0.0, 0.0,
                    "No grounded evidence in the listing text — 0 pts (unknown)."))
                continue
            align = value if want >= 0.5 else (1.0 - value)   # transparent alignment (not the LLM)
            align = max(0.0, min(1.0, align))
            state = "good" if align >= GOOD_AT else ("ok" if align >= OK_AT else "bad")
            possible = float(pref.weight)
            earned = round(possible * align, 2)
            soft_earned += earned
            soft_possible += possible
            soft_breakdown.append(DimensionScore(
                pref.key, pref.label, pref.tier, state, earned, possible,
                self._vibe_detail(state, align, earned, possible, quote)))
            provenance[pref.key] = {"source_quote": quote, "confidence": conf,
                                    "model": (prov or {}).get("model"), "extracted_at": (prov or {}).get("extracted_at")}

        # Bounded blend. Soft absent -> soft_frac := hard_frac -> total == hard-only baseline.
        hard_frac = (hard_earned / hard_possible) if hard_possible > 0 else 0.0
        soft_present = soft_possible > 0
        soft_frac = (soft_earned / soft_possible) if soft_present else hard_frac
        total = round(100.0 * ((1 - BETA) * hard_frac + BETA * soft_frac), 1)

        # Per-dimension contributions (sum == total, so the number decomposes line-by-line, I5).
        hard_factor = (1 - BETA) if soft_present else 1.0
        contributions = {}
        for d in hard.breakdown:
            contributions[d.key] = round(hard_factor * (d.earned / hard_possible) * 100, 2) if hard_possible > 0 else 0.0
        for d in soft_breakdown:
            contributions[d.key] = round(BETA * (d.earned / soft_possible) * 100, 2) if soft_present else 0.0

        breakdown = list(hard.breakdown) + soft_breakdown
        violations = _faithfulness_violations(hard.breakdown, soft_breakdown, contributions, total)
        metrics = dict(hard.metrics)
        metrics.update({
            "fit": total,
            "channels": {
                "hard": {"earned": round(hard_earned, 2), "possible": round(hard_possible, 2),
                         "pct": round(100 * hard_frac, 1), "weight": round(1 - BETA, 2)},
                "soft": {"earned": round(soft_earned, 2), "possible": round(soft_possible, 2),
                         "pct": round(100 * soft_frac, 1) if soft_present else None, "weight": BETA,
                         "axes": len(soft_prefs), "covered": covered},
            },
            "explanation_provenance": provenance,
            "soft_coverage": (round(covered / len(soft_prefs), 2) if soft_prefs else None),
            "contributions": contributions,
            "faithfulness_violations": len(violations),
        })
        return ScoreResult(total=total, blocked=hard.blocked, breakdown=breakdown,
                           flags=hard.flags, metrics=metrics, engine_version=self.version)

    @staticmethod
    def _vibe_detail(state, align, earned, possible, quote) -> str:
        """A DETERMINISTIC template projection of the numbers — the LLM authors no verdict
        prose; only the verbatim quote is shown, as the listing's own words (faithful by
        construction — the words cannot contradict the earned/possible they describe)."""
        pct = f"{align:.0%}"
        lead = {"good": "Listing text supports it",
                "ok": "Listing text partly supports it",
                "bad": "Listing text points the other way"}.get(state, "Listing text")
        return f'{lead}: "{quote}" — {pct} aligned, {earned:g} of {possible:g} pts.'


def _faithfulness_violations(hard_bd, soft_bd, contributions, total) -> list:
    """I2/I5 belt-and-suspenders: the explanation can never contradict the number.
    (a) polarity (both channels) — a good/ok line must have earned>0 (a positively-framed
    line can't claim 0 points); bad may earn ≥0 (directional anti-alignment is allowed).
    (b) soft-channel abstention — a soft 'unknown' abstains: earned==0 AND possible==0 (a
    silent vibe axis never dilutes; the hard channel's 'unknown' legitimately dilutes with
    possible=weight, so this stricter rule applies to soft only). (c) arithmetic — the
    per-line contributions sum to the total. Returns violations (empty == faithful)."""
    v = []
    for d in list(hard_bd) + list(soft_bd):
        if d.state in ("good", "ok") and not d.earned > 0:
            v.append(f"{d.key}: state '{d.state}' but earned {d.earned}")
    for d in soft_bd:
        if d.state == "unknown" and not (d.earned == 0 and d.possible == 0):
            v.append(f"{d.key}: soft 'unknown' but earned {d.earned} / possible {d.possible}")
    if abs(sum(contributions.values()) - total) > 0.3:
        v.append(f"contributions {round(sum(contributions.values()), 2)} != total {total}")
    return v
