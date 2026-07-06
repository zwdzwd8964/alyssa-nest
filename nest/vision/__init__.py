"""G10 vision engine — read/understand/evaluate the local listing-photo archive.

A self-contained module (the modular boundary the director asked for): a GPT-5-vision
provider with one logged choke-point, a fixed grounded output contract, a registry of
competing engines (the Pick tournament's finalists), per-image caching, and
listing-level aggregation. It PRODUCES vision data; it is deliberately NOT wired into
the scorer or ranking this generation (the hard G10 boundary).
"""
from .provider import (
    available_vision,
    get_vision_provider,
    image_content_hash,
)
from .engines import (
    analyze_listing,
    available_vision_engines,
    get_vision_engine,
    DEFAULT_ENGINE,
)
from .evaluation import run_corpus_eval
from .labels import VISION_LABELS
from . import jobs                     # G10 freeze fix: single-flight background job runner

__all__ = [
    "available_vision",
    "get_vision_provider",
    "image_content_hash",
    "analyze_listing",
    "available_vision_engines",
    "get_vision_engine",
    "DEFAULT_ENGINE",
    "run_corpus_eval",
    "VISION_LABELS",
    "jobs",
]
