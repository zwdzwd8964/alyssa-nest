"""Minimal stdlib HTTP for discovery adapters.

Kept tiny (no new dependencies — M8 stays lean) and isolated so tests can mock
``get_json`` without touching the network. Only discovery adapters call this, and
only from an explicit, user-initiated search (I3).
"""
from __future__ import annotations

import json
import urllib.request


def get_json(url: str, headers: dict = None, timeout: int = 12):
    """GET ``url`` and parse a JSON body. Raises on network/HTTP/JSON errors — the
    caller (a DiscoverySource) is responsible for turning that into an empty result
    so a provider hiccup never crashes Alyssa's search."""
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https hosts)
        return json.loads(resp.read().decode("utf-8"))
