"""G15.3: recover a captured page's StreetEasy address from the page itself.

The Save-As import (templates/import.html) reads a file the user saved from their own
browser, so it cannot know the page's URL and posts ``url: ''`` — which the /capture shape
guard rejected every time. Everything needed is usually inside the file, though, so this
module READS it back (never guesses, never fetches anything — I2/I3), in this order:

    1. Chrome's "Mark of the Web" comment:  <!-- saved from url=(0071)https://streeteasy.com/... -->
    2. <link rel="canonical" href="...">
    3. <meta property="og:url" content="...">
    4. a "url" inside an ld+json block that points at a StreetEasy page

Only a ``https://streeteasy.com`` or ``https://www.streeteasy.com`` address with a real path is
accepted (the site root — e.g. the Organization url in StreetEasy's ld+json — says nothing
about which listing the page shows). Pure functions; no I/O.
"""
from __future__ import annotations

import html as _html
import json
import re
from typing import Optional
from urllib.parse import urlsplit

_SE_HOSTS = {"streeteasy.com", "www.streeteasy.com"}

_SAVED_FROM = re.compile(r"<!--\s*saved from url=\(\s*\d+\s*\)\s*(\S+?)\s*-->", re.I)
_LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
_META_TAG = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"""([^\s=/>"']+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+))""")
_LDJSON = re.compile(r"<script\b[^>]*type\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script>",
                     re.I | re.S)


def is_streeteasy_url(url) -> bool:
    """True for an absolute https StreetEasy address (streeteasy.com or www.) with no
    userinfo or odd port. A lookalike host, http, or a bare string is refused."""
    s = str(url or "").strip()
    if not s:
        return False
    try:
        parts = urlsplit(s)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or port not in (None, 443):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    return (parts.hostname or "").lower() in _SE_HOSTS


def _listing_page(url) -> Optional[str]:
    """A StreetEasy address that names a page (not the bare site root), cleaned of entities."""
    s = _html.unescape(str(url or "")).strip()
    if not is_streeteasy_url(s):
        return None
    if urlsplit(s).path.strip("/") == "":
        return None
    return s.split("#", 1)[0]


def _attrs(tag: str) -> dict:
    out = {}
    for m in _ATTR.finditer(tag):
        name = m.group(1).lower()
        if name not in out:
            out[name] = next((g for g in m.groups()[1:] if g is not None), "")
    return out


def _from_saved_comment(page: str) -> Optional[str]:
    for m in _SAVED_FROM.finditer(page):
        found = _listing_page(m.group(1))
        if found:
            return found
    return None


def _from_canonical(page: str) -> Optional[str]:
    for m in _LINK_TAG.finditer(page):
        a = _attrs(m.group(0))
        if "canonical" in (a.get("rel") or "").lower().split():
            found = _listing_page(a.get("href"))
            if found:
                return found
    return None


def _from_og_url(page: str) -> Optional[str]:
    for m in _META_TAG.finditer(page):
        a = _attrs(m.group(0))
        if (a.get("property") or a.get("name") or "").lower() == "og:url":
            found = _listing_page(a.get("content"))
            if found:
                return found
    return None


# ld+json node types that describe THE page itself (vs. the many listings a page may mention).
_PAGE_TYPES = {"itempage", "webpage", "realestatelisting", "collectionpage", "searchresultspage"}


def _walk_urls(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "url" and isinstance(v, str):
                yield v
            else:
                yield from _walk_urls(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_urls(v)


def _nodes(data):
    """Top-level ld+json nodes: the object(s) themselves plus any @graph members."""
    items = data if isinstance(data, list) else [data]
    for it in items:
        if isinstance(it, dict):
            yield it
            for g in it.get("@graph") or []:
                if isinstance(g, dict):
                    yield g


def _types(node) -> set:
    t = node.get("@type")
    t = t if isinstance(t, list) else [t]
    return {str(x).lower() for x in t if x}


def _first(v):
    return v[0] if isinstance(v, list) and v else v


def _page_node_url(node) -> Optional[str]:
    """The address a page-describing node names for itself: its url / @id, else the url of
    what it is about (StreetEasy's detail ItemPage carries it as about.offers.url)."""
    cands = [node.get("url"), node.get("@id")]
    for key in ("about", "mainEntity"):
        inner = _first(node.get(key))
        if isinstance(inner, dict):
            offers = _first(inner.get("offers"))
            cands += [inner.get("url"), offers.get("url") if isinstance(offers, dict) else None]
    for c in cands:
        found = _listing_page(c) if isinstance(c, str) else None
        if found:
            return found
    return None


def _from_ldjson(page: str) -> Optional[str]:
    """Conservative on purpose. A real search page has no canonical/og:url and its ld+json
    lists MANY listing urls (and a detail page lists 'similar' ones), so 'the first url' would
    mislabel a search page as some listing's detail page. Accept (a) the url a page-describing
    node (ItemPage/WebPage/...) names for itself, else (b) a url only when the blocks contain
    exactly ONE distinct StreetEasy page url. Anything ambiguous yields None — never a guess."""
    blocks = []
    for m in _LDJSON.finditer(page):
        raw = m.group(1).strip()
        try:
            blocks.append(json.loads(raw))
        except (ValueError, TypeError):
            try:
                blocks.append(json.loads(_html.unescape(raw)))
            except (ValueError, TypeError):
                continue
    for data in blocks:
        for node in _nodes(data):
            if _types(node) & _PAGE_TYPES:
                found = _page_node_url(node)
                if found:
                    return found
    distinct = []
    for data in blocks:
        for u in _walk_urls(data):
            found = _listing_page(u)
            if found and found not in distinct:
                distinct.append(found)
    return distinct[0] if len(distinct) == 1 else None


def derive_streeteasy_url(page_html) -> Optional[str]:
    """The StreetEasy address a saved/captured page came from, read from the page itself
    (saved-from comment, canonical, og:url, ld+json — in that order), or None."""
    page = str(page_html or "")
    if not page.strip():
        return None
    for finder in (_from_saved_comment, _from_canonical, _from_og_url, _from_ldjson):
        found = finder(page)
        if found:
            return found
    return None
