"""The scoring interface.

Scoring is deliberately behind a small interface so future evolution (generating
and comparing multiple scoring strategies — Open/Pick mode) means writing a new
``ScoringEngine`` and registering it, without touching data, domain, or UI code.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field

from ..models import Score


@dataclass
class DimensionScore:
    """One line of the explanation: what this dimension contributed and why."""

    key: str
    label: str
    tier: str          # must / nice / deal_breaker
    state: str         # good / ok / bad / triggered / clear / unknown
    earned: float      # points contributed
    possible: float    # points it could have contributed
    detail: str        # human-readable reason


@dataclass
class ScoreResult:
    """The full, explainable output of a scoring pass."""

    total: float                 # 0..100 fit
    blocked: bool                # a deal-breaker was triggered
    breakdown: list = field(default_factory=list)   # list[DimensionScore]
    flags: list = field(default_factory=list)       # list[dict] surfaced risks
    metrics: dict = field(default_factory=dict)     # derived NYC numbers
    engine_version: str = ""

    def to_model(self, listing_id: int) -> Score:
        """Convert to the persistable ``Score`` model (breakdown -> list[dict])."""
        return Score(
            listing_id=listing_id,
            total=self.total,
            blocked=self.blocked,
            breakdown=[asdict(d) if isinstance(d, DimensionScore) else d for d in self.breakdown],
            flags=self.flags,
            metrics=self.metrics,
            engine_version=self.engine_version,
        )


class ScoringEngine(ABC):
    """A strategy for scoring a listing against Alyssa's current preferences."""

    name: str = "base"
    version: str = "base"

    @abstractmethod
    def score(self, listing, preferences: list, config: dict) -> ScoreResult:
        """Score one listing. Must be fully explainable: every point in ``total``
        has to be traceable to an entry in ``breakdown``."""
        raise NotImplementedError
