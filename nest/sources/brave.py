"""Brave Search discovery adapter (North Star M3).

Brave's Web Search API queries Brave's OWN independent crawl index (it is NOT a
Google-SERP reseller), so it clears the non-abusive floor. It is a DISCOVERY /
LEAD source: it returns candidate listing URLs (title + link + snippet). It never
supplies — and this adapter never fabricates — rent or the decisive NYC fee fields.
Snippets are deliberately NOT parsed for fees / no-fee / stabilization (a flagged
honesty crack); the snippet is kept only as a note. The user opens a lead and
captures the real data with the bookmarklet.

Cost: metered, ~$5/mo credit. Runs only on an explicit, user-initiated search.
"""
from __future__ import annotations

import urllib.parse

from ..config import get_secret
from . import _http
from .base import DiscoverySource

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"


class BraveDiscoverySource(DiscoverySource):
    name = "brave"
    label = "Brave Search — web leads"
    cost_tier = "paid"
    requires_key = True
    key_name = "brave_api_key"
    saves_listings = False   # lead-only: URLs to open & capture, never saved as scored stubs

    def discover(self, criteria: dict, settings: dict) -> list:
        key = get_secret(self.key_name, settings)
        if not key:
            return []
        url = BRAVE_URL + "?" + urllib.parse.urlencode(
            {"q": self._build_query(criteria), "count": "10", "country": "us"})
        headers = {"X-Subscription-Token": key, "Accept": "application/json"}
        try:
            data = _http.get_json(url, headers=headers)
        except Exception:
            return []

        results = (((data or {}).get("web") or {}).get("results")) or []
        seen = set()
        stubs = []
        for r in results:
            if not isinstance(r, dict):
                continue
            link = (r.get("url") or "").strip()
            if not link or link in seen:
                continue
            seen.add(link)
            snippet = (r.get("description") or "").strip()
            stubs.append({
                "source": self.name,
                "title": (r.get("title") or "").strip(),
                "url": link,
                "neighborhood": criteria.get("area") or "",
                "notes": (snippet + "\n\n" if snippet else "")
                + "Discovered via Brave Search (Powered by Brave Search). Open the page and capture "
                "it to read the rent, fees, and deposit — nothing here is confirmed.",
            })
            # A pure lead: no rent / beds / fees are set. Capture fills the truth (I2).
        return stubs

    def _build_query(self, criteria: dict) -> str:
        parts = []
        beds = criteria.get("beds_min")
        if beds not in (None, ""):
            try:
                b = int(float(beds))
                parts.append("studio" if b == 0 else f"{b} bedroom")
            except (TypeError, ValueError):
                pass
        area = (criteria.get("area") or "").strip()
        if area:
            parts.append(area)
        parts.append("apartment for rent")
        pmax = criteria.get("price_max")
        if pmax not in (None, ""):
            try:
                parts.append(f"under ${int(float(pmax))}")
            except (TypeError, ValueError):
                pass
        parts.append("NYC no fee")
        return " ".join(parts)
