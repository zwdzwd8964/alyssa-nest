"""Offline commute estimate — a pure, zero-network, explainable NYC transit heuristic.

The graceful-degrade fallback for when online routing (Google) has no key or no
network (North Star v1.4 keeps this as the offline path, not the privacy default).
It beats a straight line by accounting for walk-to-station + a transit leg + walk-
from-station, with a transfer penalty when the two nearest stations share no line.

It is NOT a trained model: with no local commute dataset and the I5 explainability
requirement, a neural net would be untrainable and opaque here — this honest,
labelled heuristic is the right fallback. EVERY return is LABELLED ('estimated' via
source 'subway_graph', or 'rough') and carries an I5 derivation string; it never
emits a bare number. No DB / web imports — unit-testable exactly like nyc_rules.
"""
from __future__ import annotations

from math import asin, cos, radians, sin, sqrt

# --- Tuning surface (named constants — the only knobs) ------------------------
WALK_MIN_PER_KM = 12.0        # ~5 km/h walking
TRANSIT_MIN_PER_KM = 3.0      # subway incl. dwell, over straight-line between stations
TRANSFER_PENALTY_MIN = 6.0    # one line change
BOARD_MIN = 3.0              # fixed wait / board time
ROUGH_MIN_PER_KM = 6.0        # no-subway fallback (mixed modes), over straight-line
MAX_STATION_WALK_KM = 1.6     # beyond this, no usable station -> labelled 'rough'

# Compact, representative NYC station set: (name, lat, lng, {lines}). Approximate
# coordinates from public data, TRIMMED on purpose — a point beyond MAX_STATION_WALK_KM
# of any station (e.g. a NJ/PATH listing) honestly falls to the 'rough' floor, where
# online Google routing (with a key) is the accurate path. Extend freely.
_STATIONS = [
    ("Times Sq-42 St", 40.7557, -73.9870, {"1", "2", "3", "7", "N", "Q", "R", "W", "S"}),
    ("Grand Central-42 St", 40.7527, -73.9772, {"4", "5", "6", "7", "S"}),
    ("34 St-Herald Sq", 40.7497, -73.9877, {"B", "D", "F", "M", "N", "Q", "R", "W"}),
    ("34 St-Penn Station", 40.7509, -73.9910, {"1", "2", "3"}),
    ("14 St-Union Sq", 40.7359, -73.9906, {"4", "5", "6", "L", "N", "Q", "R", "W"}),
    ("W 4 St-Wash Sq", 40.7323, -74.0007, {"A", "C", "E", "B", "D", "F", "M"}),
    ("Fulton St", 40.7099, -74.0067, {"2", "3", "4", "5", "A", "C", "J", "Z"}),
    ("59 St-Columbus Circle", 40.7681, -73.9819, {"1", "A", "B", "C", "D"}),
    ("72 St", 40.7784, -73.9819, {"1", "2", "3"}),
    ("86 St", 40.7887, -73.9760, {"1"}),
    ("96 St", 40.7940, -73.9725, {"1", "2", "3"}),
    ("116 St-Columbia", 40.8076, -73.9642, {"1"}),
    ("125 St", 40.8110, -73.9526, {"4", "5", "6"}),
    ("Astoria-Ditmars Blvd", 40.7752, -73.9120, {"N", "W"}),
    ("Astoria Blvd", 40.7702, -73.9177, {"N", "W"}),
    ("30 Av", 40.7669, -73.9214, {"N", "W"}),
    ("Broadway", 40.7619, -73.9257, {"N", "W"}),
    ("36 Av", 40.7566, -73.9297, {"N", "W"}),
    ("Queensboro Plaza", 40.7511, -73.9403, {"N", "W", "7"}),
    ("Court Sq", 40.7470, -73.9455, {"E", "M", "G", "7"}),
    ("Bedford Av", 40.7171, -73.9569, {"L"}),
    ("Lorimer St", 40.7141, -73.9502, {"L", "G"}),
    ("Grand St", 40.7218, -73.9401, {"L"}),
    ("Atlantic Av-Barclays", 40.6844, -73.9766, {"2", "3", "4", "5", "B", "D", "N", "Q", "R"}),
    ("Jay St-MetroTech", 40.6923, -73.9873, {"A", "C", "F", "R"}),
    ("Bergen St", 40.6809, -73.9750, {"F", "G"}),
    ("7 Av", 40.6663, -73.9800, {"F", "G"}),
]


def _haversine_km(a, b) -> float:
    (lat1, lon1), (lat2, lon2) = a, b
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    x = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(x))


def _nearest(point):
    best, best_km = None, 1e9
    for name, lat, lng, lines in _STATIONS:
        km = _haversine_km(point, (lat, lng))
        if km < best_km:
            best, best_km = (name, lat, lng, lines), km
    if best is None:
        return None
    return (*best, best_km)   # (name, lat, lng, lines, dist_km)


def estimate(anchor_coord, listing_coord) -> dict:
    """Return {minutes, source, detail}. Coords are (lat, lng) or None.

    source is 'subway_graph' (a real station-based estimate), 'rough' (no station in
    walking range → straight-line mixed-mode), or 'none' (missing coordinates). The
    caller labels the UI with this source; a number is never shown without it."""
    if not anchor_coord or not listing_coord:
        return {"minutes": None, "source": "none", "detail": "no coordinates"}

    straight = _haversine_km(anchor_coord, listing_coord)
    o, d = _nearest(anchor_coord), _nearest(listing_coord)
    if not o or not d or o[4] > MAX_STATION_WALK_KM or d[4] > MAX_STATION_WALK_KM:
        mins = round(straight * ROUGH_MIN_PER_KM + BOARD_MIN)
        return {"minutes": mins, "source": "rough",
                "detail": f"~{straight:.1f} km straight-line, no subway station within walking "
                          "distance — rough mixed-mode estimate"}

    walk_o = o[4] * WALK_MIN_PER_KM
    walk_d = d[4] * WALK_MIN_PER_KM
    ride_km = _haversine_km((o[1], o[2]), (d[1], d[2]))
    transfers = 0 if (o[3] & d[3]) else 1
    ride = ride_km * TRANSIT_MIN_PER_KM + transfers * TRANSFER_PENALTY_MIN
    total = round(BOARD_MIN + walk_o + ride + walk_d)

    common = sorted(o[3] & d[3])
    leg = f"{common[0]} train" if common else f"{transfers} transfer"
    detail = (f"walk {round(walk_o)} min to {o[0]} + {leg} ~{round(ride)} min + "
              f"walk {round(walk_d)} min from {d[0]}")
    return {"minutes": total, "source": "subway_graph", "detail": detail}
