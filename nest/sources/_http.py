"""Minimal stdlib HTTP for discovery adapters.

Kept tiny (no new dependencies — M8 stays lean) and isolated so tests can mock
``get_json`` without touching the network. Only discovery adapters call this, and
only from an explicit, user-initiated search (I3).
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but drop the caller's headers when one changes scheme or host.

    urllib's default handler copies every request header onto the redirected request, so a
    credential header (the hub sync's X-Nest-Token) would follow a 302 to any other host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            a = urllib.parse.urlsplit(req.full_url)
            b = urllib.parse.urlsplit(new.full_url)
            if (a.scheme.lower(), a.netloc.lower()) != (b.scheme.lower(), b.netloc.lower()):
                new.headers = {}
        return new


_OPENER = urllib.request.build_opener(_SameHostRedirect)


def get_json(url: str, headers: dict = None, timeout: int = 12):
    """GET ``url`` and parse a JSON body. Raises on network/HTTP/JSON errors — the
    caller (a DiscoverySource) is responsible for turning that into an empty result
    so a provider hiccup never crashes Alyssa's search. A redirect to another host never
    carries the caller's headers along (see ``_SameHostRedirect``)."""
    req = urllib.request.Request(url, headers=headers or {})
    with _OPENER.open(req, timeout=timeout) as resp:  # noqa: S310 (fixed https hosts)
        return json.loads(resp.read().decode("utf-8"))
