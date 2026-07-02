"""Building-level rent-stabilization signal from free public data (DHCR/DOF via
nycdb ``rentstab``).

Honesty (I2): this attaches a caveated BUILDING-LEVEL signal to ``attributes`` —
it never sets the unit-level ``is_rent_stabilized`` boolean, which only the
listing itself can confirm. A building being on the registered list does NOT prove
a specific unit is stabilized.

The dataset is an optional local JSON at ``data/enrichment/rentstab.json`` mapping
a normalized street address to ``{"units": N, "as_of": "2023"}``. It ships EMPTY
(the app runs fine without it); a G3 loader will populate it from nycdb. Until
then this enricher is a clean no-op.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import DATA_DIR

_DATASET_PATH = Path(DATA_DIR) / "enrichment" / "rentstab.json"
_cache = None


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(_DATASET_PATH.read_text(encoding="utf-8"))
        except Exception:
            _cache = {}
    return _cache


def reset_cache() -> None:
    """Drop the in-memory dataset cache (used by tests / after a reload)."""
    global _cache
    _cache = None


def _norm_addr(fields: dict) -> str:
    addr = str(fields.get("address") or "").strip().lower()
    # Drop a trailing ", city, ST zip" tail and collapse whitespace for matching.
    addr = re.split(r",", addr)[0]
    return " ".join(addr.split())


def enrich(fields: dict) -> dict:
    data = _load()
    if not data:
        return fields
    entry = data.get(_norm_addr(fields))
    if not entry:
        return fields
    attrs = dict(fields.get("attributes") or {})
    attrs["rentstab_building_signal"] = {
        "units": entry.get("units"),
        "as_of": entry.get("as_of", "unknown"),
        "note": "This building is on the registered rent-stabilized list (voluntary DOF/DHCR data, "
                "may be incomplete). A BUILDING-LEVEL signal only — not proof this unit is stabilized. "
                "Verify the specific unit with DHCR.",
    }
    fields["attributes"] = attrs
    return fields
