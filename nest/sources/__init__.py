"""Listing sources (adapter pattern). v0 ships offline sources only."""
from __future__ import annotations

from .base import ListingSource
from .capture import BrowserCaptureSource
from .manual import ManualEntrySource
from .paste import PasteParseSource

_SOURCE_CLASSES = (ManualEntrySource, PasteParseSource, BrowserCaptureSource)
_SOURCES = {s.name: s for s in _SOURCE_CLASSES}


def get_source(name: str) -> ListingSource:
    if name not in _SOURCES:
        raise KeyError(f"Unknown listing source '{name}'. Available: {sorted(_SOURCES)}")
    return _SOURCES[name]()


def available_sources() -> list:
    return [(s.name, s.label) for s in _SOURCE_CLASSES]
