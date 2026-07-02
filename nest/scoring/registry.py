"""Scoring engine registry — the pluggability seam.

Engines register themselves with the ``@register`` decorator. Selecting or adding
a strategy is a one-line change here or a new module; nothing else needs to know.
"""
from __future__ import annotations

from typing import Dict, Type

from .base import ScoringEngine

_ENGINES: Dict[str, Type[ScoringEngine]] = {}


def register(cls: Type[ScoringEngine]) -> Type[ScoringEngine]:
    """Class decorator: register an engine under its ``name``."""
    _ENGINES[cls.name] = cls
    return cls


def get_engine(name: str) -> ScoringEngine:
    if name not in _ENGINES:
        raise KeyError(f"Unknown scoring engine '{name}'. Available: {sorted(_ENGINES)}")
    return _ENGINES[name]()


def available_engines() -> list:
    return sorted(_ENGINES)
