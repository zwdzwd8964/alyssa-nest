"""Scoring layer. Importing this package registers the built-in engine(s)."""
from .base import DimensionScore, ScoreResult, ScoringEngine  # noqa: F401
from .registry import available_engines, get_engine, register  # noqa: F401
from . import weighted_rule_scorer  # noqa: F401  (side effect: registers the v0 engine)
from . import lean_minimal_scorer   # noqa: F401  (side effect: registers the G8 engine)
