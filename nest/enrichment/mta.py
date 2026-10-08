"""G18 §3.7 (D10) — the subway walk estimated from a listing's map coordinates, offline and $0.

StreetEasy publishes a building's nearest stations (``transit_proximity``) only on a captured detail
page, so a listing that has coordinates but no transit row knows nothing about its subway. This module
measures the straight-line distance to the nearest station in a vendored copy of NY Open Data's "MTA
Subway Stations" table (``mta_stations.csv``, beside ``dhcr_sample.csv``) and turns it into minutes
with the SAME G15.3 walk rule StreetEasy's distances go through (``data_foundation.walk_minutes``,
``ceil(ft*1.25/264)``), so the two sources read on one scale.

Honesty (I2): the result is an ESTIMATE and is labelled as one ("est. from map distance · <station>").
Two guards: nothing beyond 1 mile (no station within walking distance is not a number to score), and
nothing for a listing KNOWN to be outside the five boroughs (D21 — a New Jersey listing's nearest
station is across the Hudson). An unknown locality relies on the 1-mile guard alone. A StreetEasy
transit row outranks this estimate (the §3.6 ladder); the CALLER enforces that, and the human lock.

PURE: no DB, no network. The table is read once and cached; ``build_table`` re-vendors it from a fresh
NY Open Data download (its header records the source, date, row count, licence and raw checksum).
"""
from __future__ import annotations

import csv
import hashlib
import math
from collections import namedtuple
from pathlib import Path

from .. import data_foundation as _df   # module import: data_foundation may import this module
from .. import normalize

TABLE_PATH = Path(__file__).with_name("mta_stations.csv")
SOURCE_URL = "https://data.ny.gov/resource/39hk-dx4f.csv"
LICENCE = "NY State Open Data terms of use"
# The columns kept from the download (the rest — ADA notes, direction labels, structure — is unused).
COLUMNS = ("gtfs_stop_id", "complex_id", "stop_name", "borough", "daytime_routes",
           "gtfs_latitude", "gtfs_longitude")
# Staten Island Railway rows are in the download but are not the subway.
EXCLUDED_DIVISIONS = frozenset({"SIR"})

# Provenance ``from`` value, and the label shown wherever the estimate is.
SOURCE = "mta_stations"
LABEL_PREFIX = "est. from map distance"
# The 1-mile guard, in straight-line feet (inclusive: exactly one mile still estimates).
MAX_FEET = 5280
_EARTH_M = 6371000.0                    # the same mean radius data_foundation._metres uses
_FEET_PER_M = 1 / 0.3048

Station = namedtuple("Station", "stop_id complex_id name borough routes lat lng")

_cache = None


def _decomment(fh):
    for line in fh:
        if not line.lstrip().startswith("#"):
            yield line


def _number(val):
    """A finite float from a number or numeric string, else None (a bool is never a coordinate)."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(str(val).strip())
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _coords(lat, lng):
    """``(lat, lng)`` as floats when both are real coordinates, else None."""
    la, ln = _number(lat), _number(lng)
    if la is None or ln is None or not (-90 <= la <= 90) or not (-180 <= ln <= 180):
        return None
    return la, ln


def load_stations(path=None):
    """The station table as a tuple of ``Station`` rows ('#' comment lines skipped). A row
    without usable coordinates or a stop id is dropped, never guessed. The default table is
    cached; an explicit ``path`` is read fresh (tests)."""
    global _cache
    if path is None and _cache is not None:
        return _cache
    p = Path(path) if path else TABLE_PATH
    out = []
    with open(p, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(_decomment(fh)):
            stop_id = (row.get("gtfs_stop_id") or "").strip()
            at = _coords(row.get("gtfs_latitude"), row.get("gtfs_longitude"))
            if not stop_id or at is None:
                continue
            out.append(Station(stop_id, (row.get("complex_id") or "").strip(),
                               (row.get("stop_name") or "").strip(),
                               (row.get("borough") or "").strip(),
                               tuple((row.get("daytime_routes") or "").split()), at[0], at[1]))
    stations = tuple(out)
    if path is None:
        _cache = stations
    return stations


def reset_cache():
    """Drop the cached table (tests / after a re-vendor)."""
    global _cache
    _cache = None


def distance_feet(lat1, lng1, lat2, lng2):
    """Great-circle (haversine) distance in feet between two points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_M * math.asin(math.sqrt(min(1.0, x))) * _FEET_PER_M


def nearest_station(lat, lng, stations=None):
    """PURE: the nearest station to ``(lat, lng)`` by straight-line distance, as
    ``{station, lines, distance_feet, stop_id, complex_id, borough}``; None for unusable
    coordinates or an empty table. ``distance_feet`` is whole feet (as StreetEasy's are).
    Ties break on the GTFS stop id, so the answer never depends on row order. ``lines`` are
    StreetEasy-style ("A, C, E"): the nearest stop's daytime routes, then those of the other
    stops in the same station complex (Times Sq-42 St also serves the A/C/E platform), nearest
    first."""
    at = _coords(lat, lng)
    table = load_stations() if stations is None else stations
    if at is None or not table:
        return None
    ranked = sorted(((distance_feet(at[0], at[1], s.lat, s.lng), s.stop_id, s) for s in table),
                    key=lambda t: (t[0], t[1]))
    dist, _, best = ranked[0]
    lines = list(best.routes)
    if best.complex_id:
        for _, _, s in ranked[1:]:
            if s.complex_id == best.complex_id:
                lines.extend(r for r in s.routes if r not in lines)
    return {"station": best.name, "lines": ", ".join(lines),
            "distance_feet": int(math.floor(dist + 0.5)), "stop_id": best.stop_id,
            "complex_id": best.complex_id, "borough": best.borough}


def label(station):
    """The display label for an estimate: 'est. from map distance · <station>'."""
    name = (station or "").strip()
    return f"{LABEL_PREFIX} \u00b7 {name}" if name else LABEL_PREFIX


def estimate(lat, lng, borough_ok, stations=None):
    """PURE: the subway walk estimate for a listing at ``(lat, lng)``, or None.

    ``borough_ok`` is the D21 locality test (``normalize.in_five_boroughs``): False (known to be
    outside New York City) gives None; True or None (unknown) go on, and the 1-mile guard alone
    then decides. Beyond ``MAX_FEET`` straight-line feet -> None. Otherwise::

        {"subway_walk_min": int, "nearest_subway": str, "subway_lines": str,
         "distance_feet": int, "label": str,
         "provenance": {"subway_walk_min": {...}, "nearest_subway": {...}, "subway_lines": {...}}}

    The provenance entries mirror G15.3's ``derive_fills`` shape with ``from: 'mta_stations'``
    (minutes: ``rule``, ``value``, ``estimate: True``, ``label``; station/lines: ``value``), ready
    for ``attributes['derived']``. Which of the three targets to fill — only blanks, never over a
    StreetEasy transit row or a human value — is the caller's decision."""
    if borough_ok is False:
        return None
    st = nearest_station(lat, lng, stations)
    if st is None or st["distance_feet"] > MAX_FEET:
        return None
    minutes = _df.walk_minutes(st["distance_feet"])
    if minutes is None:
        return None
    text = label(st["station"])
    basis = {"from": SOURCE, "station": st["station"], "lines": st["lines"],
             "distance_feet": st["distance_feet"], "stop_id": st["stop_id"]}
    return {
        "subway_walk_min": minutes,
        "nearest_subway": st["station"],
        "subway_lines": st["lines"],
        "distance_feet": st["distance_feet"],
        "label": text,
        "provenance": {
            "subway_walk_min": {**basis, "rule": _df.WALK_RULE, "value": minutes,
                                "estimate": True, "label": text},
            "nearest_subway": {**basis, "value": st["station"]},
            "subway_lines": {**basis, "value": st["lines"]},
        },
    }


def estimate_for(lat, lng, url=None, neighborhood=None, stations=None):
    """``estimate`` with the D21 locality test taken from a listing's URL / neighborhood."""
    return estimate(lat, lng, normalize.in_five_boroughs(url, neighborhood), stations)


def table_checksum(path=None):
    """sha256 of the vendored table with line endings normalised to LF (git's autocrlf
    checks it out as CRLF on Windows; the content is what is pinned)."""
    data = Path(path or TABLE_PATH).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def build_table(raw_path, out_path=None, retrieved=None):
    """Re-vendor the table from a NY Open Data download of ``SOURCE_URL`` (CSV): keep
    ``COLUMNS``, drop the ``EXCLUDED_DIVISIONS`` rows, and write a '#' header recording the
    source, retrieval date, row count, licence and the raw file's sha256. LF line endings.
    Returns the number of station rows written."""
    raw = Path(raw_path).read_bytes()
    text = raw.decode("utf-8-sig")
    rows = list(csv.DictReader(text.splitlines()))
    missing = [c for c in COLUMNS + ("division",) if rows and c not in rows[0]]
    if missing:
        raise ValueError(f"MTA download is missing columns: {', '.join(missing)}")
    kept = [r for r in rows if (r.get("division") or "").strip() not in EXCLUDED_DIVISIONS]
    dropped = len(rows) - len(kept)
    header = [
        "# MTA Subway Stations - NY State Open Data, vendored for G18 (subway walk from map distance).",
        f"# source: {SOURCE_URL}",
        f"# retrieved: {retrieved or 'unknown'}",
        f"# rows: {len(kept)} ({len(rows)} downloaded; {dropped} Staten Island Railway rows, "
        f"division {'/'.join(sorted(EXCLUDED_DIVISIONS))}, excluded - not the subway)",
        f"# licence: {LICENCE}",
        f"# raw sha256: {hashlib.sha256(raw).hexdigest()}",
        "# rebuild: python -c \"from nest.enrichment import mta; "
        "mta.build_table('<download.csv>', retrieved='<YYYY-MM-DD>')\"",
    ]
    p = Path(out_path) if out_path else TABLE_PATH
    with open(p, "w", newline="", encoding="utf-8") as fh:
        fh.write("\n".join(header) + "\n")
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(COLUMNS)
        for r in kept:
            w.writerow([(r.get(c) or "").strip() for c in COLUMNS])
    if out_path is None:
        reset_cache()
    return len(kept)
