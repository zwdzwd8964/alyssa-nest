"""Building-level rent-stabilization signal from public DHCR data (G15).

Honesty (I2): this attaches a caveated BUILDING-LEVEL signal to ``attributes.rentstab_building_signal``
— it NEVER sets the unit-level ``is_rent_stabilized`` boolean, which only the listing/unit can confirm.
A building being on the registered list does NOT prove a specific unit is stabilized (buildings hold
non-stabilized units too). Wiring confirmed unit-level stabilization into the score is a separate,
Human-gated decision — not this.

Data path (G15): a $0 OFFLINE loader (``build_from_csv`` / ``build_dataset``) turns a public DHCR
"Rent Stabilized Building List" CSV into ``data/enrichment/rentstab.json`` (local, gitignored), keyed
by the **canonical street address** (``normalize.canonical_address``). The join is building-level on
that address key — NOT a StreetEasy ``building_slug`` (URL-namespaced slugs like ``180-riverside-blvd``
never match an address-keyed DHCR list). A small tracked ``dhcr_sample.csv`` demonstrates the pipeline;
the real DHCR file (large, public) is dropped in locally and rebuilt. Ships empty -> a clean no-op.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from ..config import DATA_DIR
from ..normalize import canonical_address

_DATASET_PATH = Path(DATA_DIR) / "enrichment" / "rentstab.json"
SAMPLE_CSV = Path(__file__).with_name("dhcr_sample.csv")
_SOURCE_NAME = "DHCR Rent Stabilized Building List"
_NOTE = ("This building is on the registered rent-stabilized list (public DHCR/DOF data, may be "
         "incomplete). A BUILDING-LEVEL signal only — not proof this unit is stabilized. Confirm the "
         "specific unit with DHCR.")

_cache = None

# Flexible header aliases so a DHCR / nycdb building CSV loads without hand-editing its columns.
_ADDR_COLS = ("address", "bldg_address", "street_address", "buildingaddress", "addr", "street")
_UNIT_COLS = ("units", "unitcount", "unit_count", "registeredunits", "stabilizedunits", "count")
_ASOF_COLS = ("as_of", "asof", "year", "list_year", "reg_year", "as_of_year")


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(_DATASET_PATH.read_text(encoding="utf-8"))
        except Exception:
            _cache = {}
    return _cache


def reset_cache() -> None:
    """Drop the in-memory dataset cache (used by tests / after a rebuild)."""
    global _cache
    _cache = None


def _pick(low: dict, cols) -> str | None:
    for c in cols:
        if c in low and str(low[c]).strip():
            return str(low[c]).strip()
    return None


def build_dataset(rows, out_path=None) -> dict:
    """Build ``{canonical_address: {units, as_of}}`` from DHCR CSV rows and persist it ($0/offline).
    The canonical street address is the building-level join key; a row with no usable address is
    skipped (never fabricated)."""
    out: dict = {}
    for raw in rows:
        low = {(k or "").strip().lower(): v for k, v in raw.items()}
        key = canonical_address(_pick(low, _ADDR_COLS))
        if not key:
            continue
        units_raw = _pick(low, _UNIT_COLS)
        try:
            units = int(float(units_raw)) if units_raw is not None else None
        except (TypeError, ValueError):
            units = None
        out[key] = {"units": units, "as_of": _pick(low, _ASOF_COLS) or "unknown"}
    path = Path(out_path) if out_path else _DATASET_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=0), encoding="utf-8")
    reset_cache()
    return out


def _decomment(fh):
    for line in fh:
        if not line.lstrip().startswith("#"):
            yield line


def build_from_csv(csv_path=None, out_path=None) -> dict:
    """Read a DHCR building-list CSV (defaults to the tracked illustrative sample) and build the
    local dataset. Point ``csv_path`` at the real public DHCR file to populate for the whole corpus."""
    p = Path(csv_path) if csv_path else SAMPLE_CSV
    with open(p, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(_decomment(fh)))
    return build_dataset(rows, out_path=out_path)


def signal_for(address):
    """The building-level rent-stab signal dict for a street address, or None (no DHCR match).
    Building-level only — the caller must never treat it as unit-level certainty."""
    data = _load()
    if not data:
        return None
    key = canonical_address(address)
    entry = data.get(key) if key else None
    if not entry:
        return None
    return {"units": entry.get("units"), "as_of": entry.get("as_of", "unknown"),
            "source": _SOURCE_NAME, "note": _NOTE}


def enrich(fields: dict) -> dict:
    """Intake-time enrichment: attach the building-level signal when the listing's canonical address
    is on the DHCR list. Writes ONLY ``attributes.rentstab_building_signal``; NEVER the unit column."""
    sig = signal_for(fields.get("address"))
    if not sig:
        return fields
    attrs = dict(fields.get("attributes") or {})
    attrs["rentstab_building_signal"] = sig
    fields["attributes"] = attrs
    return fields
