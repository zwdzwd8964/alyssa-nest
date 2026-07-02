"""Listing sources (adapter pattern).

Two families:
- ``ListingSource`` — turn some raw input into ONE listing's field values
  (manual entry, paste, browser-assisted capture).
- ``DiscoverySource`` (G2) — turn generic search criteria into MANY candidate
  stubs (RentCast structured listings, Brave web leads). Stubs leave the decisive
  NYC fee fields unset; the capture source fills them (honesty, I2).
"""
from __future__ import annotations

from .base import DiscoverySource, ListingSource
from .brave import BraveDiscoverySource
from .capture import BrowserCaptureSource
from .manual import ManualEntrySource
from .paste import PasteParseSource
from .rentcast import RentCastDiscoverySource

_SOURCE_CLASSES = (ManualEntrySource, PasteParseSource, BrowserCaptureSource)
_SOURCES = {s.name: s for s in _SOURCE_CLASSES}

_DISCOVERY_CLASSES = (RentCastDiscoverySource, BraveDiscoverySource)
_DISCOVERY = {s.name: s for s in _DISCOVERY_CLASSES}


def get_source(name: str) -> ListingSource:
    if name not in _SOURCES:
        raise KeyError(f"Unknown listing source '{name}'. Available: {sorted(_SOURCES)}")
    return _SOURCES[name]()


def available_sources() -> list:
    return [(s.name, s.label) for s in _SOURCE_CLASSES]


def get_discovery_source(name: str) -> DiscoverySource:
    if name not in _DISCOVERY:
        raise KeyError(f"Unknown discovery source '{name}'. Available: {sorted(_DISCOVERY)}")
    return _DISCOVERY[name]()


def available_discovery_sources() -> list:
    """The discovery providers, as instances (so the UI can read cost_tier /
    requires_key / label and whether each is currently available)."""
    return [cls() for cls in _DISCOVERY_CLASSES]
