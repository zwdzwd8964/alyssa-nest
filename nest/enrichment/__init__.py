"""Free, local NYC enrichment (G2 scaffold — the graft from the public-first candidate).

Discovery APIs return rent/beds/address but none of NYC's decisive signals. This
package fills them from FREE, offline public data. It NEVER flips the unit-level
``is_rent_stabilized`` boolean (that would be fabrication, I2) — it writes a
caveated, BUILDING-LEVEL signal into ``attributes`` for the UI and future scoring.

G2 ships the pipeline + a rent-stabilization enricher that is a clean no-op until
its dataset is downloaded locally. Depth (HPD violations, PLUTO priors, a real
per-BBL join, dataset refresh) is queued for G3.
"""
from __future__ import annotations

from . import rentstab

# Ordered pipeline of enrichers. Each takes and returns a stub field dict.
_ENRICHERS = (rentstab.enrich,)


def enrich(fields: dict) -> dict:
    """Apply every available enricher to a stub's fields. Adds-only: it never
    removes or overwrites a known value, only fills building-level signals. Any
    enricher error is swallowed — enrichment is best-effort and must never break
    intake."""
    for fn in _ENRICHERS:
        try:
            fields = fn(fields)
        except Exception:
            continue
    return fields
