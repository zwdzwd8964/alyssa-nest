"""Routing / geocoding provider adapter (G5, North Star v1.4).

Online geocoding + routing for the map + commute feature. Provider: Google Maps
Platform. Two hard gates live in this module:

- **I3 transparency floor.** EVERY outbound call that carries Alyssa's location is
  logged to decision_log AT SEND TIME (before the request is issued), through ONE
  choke-point, so a request that leaves the machine and then fails is STILL recorded.
  Nothing is secretly exfiltrated; the log surfaces on /memory for her to audit.
- **I1 mission fidelity.** The request payload is built by whitelist functions that
  accept ONLY coordinates / an address — a Listing / Preference / settings object can
  never be passed in, so income / budget / feedback / notes / scores are structurally
  unshippable.

The server key (via get_secret) goes into the request URL only and is NEVER echoed
into a response. Graceful degrade: ``available()`` is False without a key, so the
caller uses the offline subway-graph estimate; a network error is caught by the
caller. Nest never crashes on this path.
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..config import get_secret
from ..models import DecisionLog
from . import _http

ROUTING_KEY = "gmaps_routing_key"      # server-side key (geocoding + routing)
_MATRIX_URL = "https://maps.googleapis.com/maps/api/distancematrix/json"
_DIRECTIONS_URL = "https://maps.googleapis.com/maps/api/directions/json"
_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
_URLS = {"matrix": _MATRIX_URL, "directions": _DIRECTIONS_URL, "geocode": _GEOCODE_URL}
_MATRIX_MAX_DESTS = 25
DEPARTURE_LABEL = "weekday 7:30am ET"   # the morning-commute assumption, surfaced honestly


def next_weekday_departure(hour: int = 7, minute: int = 30) -> int:
    """Unix timestamp for the next weekday at HH:MM America/New_York (Alyssa's morning
    commute). Named + documented so the UI can label the number honestly."""
    et = ZoneInfo("America/New_York")
    now = datetime.now(et)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    while target.weekday() >= 5:        # Sat=5, Sun=6 → roll to Monday
        target += timedelta(days=1)
    return int(target.timestamp())


# --- I1 whitelist request builders (coordinates / address ONLY) --------------
def build_matrix_params(origin_coord, dest_coords, mode, departure_ts) -> dict:
    params = {
        "origins": f"{origin_coord[0]},{origin_coord[1]}",
        "destinations": "|".join(f"{lat},{lng}" for lat, lng in dest_coords),
        "mode": mode,
        "units": "imperial",
    }
    if mode in ("transit", "driving"):
        params["departure_time"] = str(departure_ts)
    return params


def build_geocode_params(address) -> dict:
    return {"address": str(address)}


# --- providers ---------------------------------------------------------------
class RoutingProvider:
    name = "base"

    def available(self, settings=None) -> bool:
        return False

    def matrix(self, repo, origin, dests, mode="transit"):
        return [None] * len(dests)

    def directions(self, repo, origin, dest, mode="transit"):
        return None

    def geocode(self, repo, address):
        return None


class NullRoutingProvider(RoutingProvider):
    name = "null"


class GoogleRoutingProvider(RoutingProvider):
    name = "google"

    def __init__(self, settings=None):
        self._settings = settings or {}

    def available(self, settings=None) -> bool:
        return get_secret(ROUTING_KEY, settings if settings is not None else self._settings) is not None

    # -- the ONE logged choke-point (all Google traffic passes through it) ----
    def _logged_get_json(self, repo, endpoint, params, mode, origin, dest_ids):
        if endpoint == "geocode":
            summary = "Sent an address to Google geocoding."
        else:
            summary = (f"Sent anchor + {len(dest_ids)} listing coordinate(s) to Google "
                       f"{endpoint} ({mode}).")
        if repo is not None:
            repo.log_decision(DecisionLog(          # AT SEND TIME (before the request)
                event_type="outbound_geo",
                summary=summary,
                payload={"provider": "google", "endpoint": endpoint, "mode": mode,
                         "origin": list(origin) if origin else None,
                         "destinations_count": len(dest_ids), "destination_ids": dest_ids,
                         "departure": DEPARTURE_LABEL if mode in ("transit", "driving") else None},
            ))
        key = get_secret(ROUTING_KEY, self._settings)      # URL only — never in the log/response
        full = _URLS[endpoint] + "?" + urllib.parse.urlencode({**params, "key": key or ""})
        try:
            return _http.get_json(full)
        finally:
            try:                                    # G12: meter the billed Google call -> api_usage
                from ..costs import record_usage

                record_usage(repo, provider="google", step=endpoint, model=endpoint,
                             google_calls=1, purpose=f"google-{endpoint}", settings=self._settings)
            except Exception:
                pass

    def matrix(self, repo, origin, dests, mode="transit"):
        """origin=(lat,lng); dests=[(id, (lat,lng)), ...]. Returns [minutes|None] aligned."""
        out = [None] * len(dests)
        dep = next_weekday_departure()
        for start in range(0, len(dests), _MATRIX_MAX_DESTS):
            chunk = dests[start:start + _MATRIX_MAX_DESTS]
            ids = [str(i) for i, _ in chunk]
            params = build_matrix_params(origin, [c for _, c in chunk], mode, dep)
            try:
                data = self._logged_get_json(repo, "matrix", params, mode, origin, ids)
            except Exception:
                continue                              # the attempt was logged; caller falls back
            rows = (data or {}).get("rows") or []
            elems = (rows[0].get("elements") if rows else []) or []
            for k, el in enumerate(elems):
                if start + k < len(out) and isinstance(el, dict) and el.get("status") == "OK":
                    dur = (el.get("duration") or {}).get("value")
                    if dur is not None:
                        out[start + k] = round(dur / 60.0)
        return out

    def directions(self, repo, origin, dest, mode="transit"):
        dep = next_weekday_departure()
        params = {"origin": f"{origin[0]},{origin[1]}", "destination": f"{dest[0]},{dest[1]}", "mode": mode}
        if mode in ("transit", "driving"):
            params["departure_time"] = str(dep)
        try:
            data = self._logged_get_json(repo, "directions", params, mode, origin, ["route"])
        except Exception:
            return None
        routes = (data or {}).get("routes") or []
        if not routes:
            return None
        leg = ((routes[0].get("legs") or [{}])[0]) or {}
        parts = [self._step_label(s) for s in (leg.get("steps") or [])]
        summary = " · ".join(p for p in parts if p)
        dur = (leg.get("duration") or {}).get("value")
        return {"minutes": round(dur / 60.0) if dur else None, "summary": summary}

    @staticmethod
    def _step_label(step):
        if (step.get("travel_mode") or "").lower() == "walking":
            return "walk"
        line = (step.get("transit_details") or {}).get("line") or {}
        return line.get("short_name") or line.get("name") or ""

    def geocode(self, repo, address):
        try:
            data = self._logged_get_json(repo, "geocode", build_geocode_params(address),
                                         "geocode", None, [str(address)[:60]])
        except Exception:
            return None
        results = (data or {}).get("results") or []
        if not results:
            return None
        loc = ((results[0].get("geometry") or {}).get("location")) or {}
        lat, lng = loc.get("lat"), loc.get("lng")
        return (lat, lng) if lat is not None and lng is not None else None


def get_provider(settings) -> RoutingProvider:
    """The active routing provider — Google when a key is present, else a Null
    provider whose calls no-op so the caller uses the offline subway estimate."""
    if get_secret(ROUTING_KEY, settings) is not None:
        return GoogleRoutingProvider(settings)
    return NullRoutingProvider()
