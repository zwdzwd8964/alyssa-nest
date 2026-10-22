"""G15.3: one shared access token for the maker/admin and money/key endpoints.

The Human's decision (2026-09-29): Nest is public on Railway, so lock ONLY the maker's
tools (everything under /develop and /dev, the hub /export feed, the capture ingest and
its endpoint setting, the search API keys, paid discovery, the dedup actions, and the Harvest
runner under /harvest) behind
ONE shared token. Alyssa's everyday pages stay login-free: the list, map, top picks,
compare, a listing and its feedback, intake, preferences, "Tell the maker", Fossils and
Memory (I3 — she must always be able to audit what Nest sent out).

When ``NEST_ACCESS_TOKEN`` is unset or blank (local dev, tests), access control is OFF
and everything stays fully open, exactly as before G15.3.

Design notes
------------
- The token comes from the environment ONLY. It is never read from the settings table,
  because an open-era route (/search/keys) could once write settings.
- Credentials: a session cookie, an ``X-Nest-Token`` header, or ``Authorization: Bearer``.
  All comparisons are constant-time (``hmac.compare_digest``).
- The cookie holds HMAC-SHA256(key=token, msg="nest-session-v1"), never the raw token, so
  a browser never stores the secret and rotating the token logs every browser out.
- The bookmarklet carries HMAC-SHA256(key=token, msg="nest-capture-v1") instead, a header
  credential accepted for POST /capture ONLY (it runs inside the StreetEasy page).
- ``classify`` is the single path-based rule set the middleware in ``app.py`` enforces.
  ``ROUTE_POLICY`` is the explicit, human-readable contract: every registered route must
  appear in it (tests/test_g15_3_access.py enumerates ``app.routes`` and fails on a missing
  or stale entry, and checks that ``classify`` agrees with the table for each route), so a
  new route can neither silently become public nor silently lock Alyssa out.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from typing import Optional

ENV_TOKEN = "NEST_ACCESS_TOKEN"
COOKIE_NAME = "nest_access"
HEADER_NAME = "X-Nest-Token"
SESSION_MSG = b"nest-session-v1"
CAPTURE_MSG = b"nest-capture-v1"           # the bookmarklet's capture-only key (see capture_value)
SESSION_MAX_AGE = 365 * 24 * 3600          # one year; rotating the token ends it sooner

# Policies.
PUBLIC = "public"      # open to everyone, always
ADMIN = "admin"        # needs the token when access control is on
CAPTURE = "capture"    # POST /capture: needs the token, but answers with CORS-carrying JSON

# The shared message for a refused capture. The extension shows it when no token is saved
# (a pre-1.2 extension shows nothing); the bookmarklet has its own 401 text (build_bookmarklet).
CAPTURE_401_MESSAGE = ("Nest needs your access token — open the Nest Capture extension "
                       "Options and paste it.")

# ---------------------------------------------------------------------------
# The explicit route contract: (method, route path template) -> policy.
# ("*", path) is a mount (static files), which serves every method.
# Keep this table in step with app.py — the completeness test enforces it.
# ---------------------------------------------------------------------------
ROUTE_POLICY = {
    # --- Alyssa's everyday pages: always open --------------------------------
    ("GET", "/"): PUBLIC,
    ("GET", "/welcome"): PUBLIC,
    ("GET", "/top-picks"): PUBLIC,
    ("GET", "/map"): PUBLIC,
    ("POST", "/map/anchor"): PUBLIC,
    ("POST", "/map/toggle"): PUBLIC,
    ("POST", "/map/mode"): PUBLIC,
    ("GET", "/api/map-data"): PUBLIC,
    ("GET", "/compare"): PUBLIC,
    ("GET", "/listings/{listing_id}"): PUBLIC,
    ("POST", "/listings/{listing_id}/feedback"): PUBLIC,
    ("POST", "/listings/{listing_id}/reconsider"): PUBLIC,
    ("POST", "/listings/{listing_id}/facts"): PUBLIC,        # G18: her correction (same-origin checked)
    ("POST", "/listings/{listing_id}/facts/undo"): PUBLIC,   # G18: its Undo (same-origin checked)
    ("POST", "/listings/{listing_id}/map-session"): PUBLIC,  # G19: the map's I3 beacon (same-origin checked)
    ("POST", "/listings/{listing_id}/review"): PUBLIC,       # G19: approve / reject a reading (same-origin checked)
    # G20 (D20): approve / reject / undo what the photos answer — approving sets the field by hand,
    # like /facts, so it is hers and open the same way (same-origin checked, dataset-stamped)
    ("POST", "/listings/{listing_id}/photo-answers"): PUBLIC,
    ("GET", "/intake"): PUBLIC,
    ("POST", "/intake"): PUBLIC,
    ("POST", "/intake/paste"): PUBLIC,
    ("GET", "/capture"): PUBLIC,                 # the page; the bookmarklet only carries a token for a logged-in viewer
    ("OPTIONS", "/capture"): PUBLIC,             # CORS preflight never carries credentials
    ("GET", "/import"): PUBLIC,                  # the page; the import itself posts to /capture
    ("GET", "/search"): PUBLIC,                  # the page; running a search is locked below
    ("GET", "/preferences"): PUBLIC,
    ("POST", "/preferences"): PUBLIC,
    # G17: Alyssa can see and switch the active dataset (R5); creating, renaming and
    # archiving one are the maker's (locked when an access token is set).
    ("GET", "/preferences/databases"): PUBLIC,
    ("POST", "/preferences/databases/switch"): PUBLIC,
    ("GET", "/suggestions/new"): PUBLIC,
    ("POST", "/suggestions"): PUBLIC,
    ("GET", "/duplicates"): PUBLIC,              # the review page; the actions are locked below
    ("GET", "/fossils"): PUBLIC,
    ("GET", "/memory"): PUBLIC,                  # I3: Alyssa can always audit outbound calls
    ("POST", "/develop/inbox/{sid}/ack"): PUBLIC,   # her "got it" on the shipped ribbon on /
    ("GET", "/media/{name}"): PUBLIC,
    ("*", "/static"): PUBLIC,
    ("GET", "/login"): PUBLIC,
    ("POST", "/login"): PUBLIC,
    ("POST", "/logout"): PUBLIC,

    # --- The ingest endpoint (token-gated, CORS-aware 401) -------------------
    ("POST", "/capture"): CAPTURE,

    # --- Maker tools, money and keys: need the token --------------------------
    ("POST", "/capture/endpoint"): ADMIN,
    ("GET", "/export"): ADMIN,                   # the hub sync feed (every listing)
    ("POST", "/search"): ADMIN,                  # runs paid discovery APIs
    ("POST", "/search/keys"): ADMIN,             # writes provider API keys
    ("POST", "/duplicates/dismiss"): ADMIN,
    ("POST", "/duplicates/merge"): ADMIN,
    ("POST", "/duplicates/split"): ADMIN,
    ("POST", "/duplicates/confirm"): ADMIN,
    ("GET", "/develop/inbox"): ADMIN,
    ("POST", "/develop/inbox/{sid}/status"): ADMIN,
    ("POST", "/develop/inbox/{sid}/ship"): ADMIN,
    ("GET", "/develop/sync"): ADMIN,
    ("POST", "/develop/sync"): ADMIN,
    ("GET", "/develop/eval"): ADMIN,
    ("GET", "/develop/coverage"): ADMIN,
    ("POST", "/develop/backfill"): ADMIN,
    ("GET", "/develop/vision"): ADMIN,
    ("POST", "/develop/vision/analyze"): ADMIN,  # paid vision calls
    ("POST", "/develop/vision/eval"): ADMIN,     # paid vision calls
    ("POST", "/develop/vision/stop"): ADMIN,
    ("GET", "/develop/vision/status"): ADMIN,
    ("POST", "/develop/vision/mine"): ADMIN,     # paid vision calls
    ("GET", "/develop/notes"): ADMIN,            # G18: the descriptions' LLM reading
    ("POST", "/develop/notes/read"): ADMIN,      # paid LLM calls (confirmed count + estimate)
    ("POST", "/develop/notes/stop"): ADMIN,
    ("GET", "/develop/notes/status"): ADMIN,
    ("GET", "/develop/photo-answers"): ADMIN,            # G20: the photos' answers of the active dataset
    ("POST", "/develop/photo-answers/apply"): ADMIN,     # $0: applies stored readings to the six fields
    ("POST", "/develop/photo-answers/read"): ADMIN,      # paid vision calls (confirmed count + estimate)
    ("POST", "/develop/photo-answers/stop"): ADMIN,
    ("GET", "/develop/photo-answers/status"): ADMIN,
    ("GET", "/develop/photo-lab"): ADMIN,               # G20: the photo labeling lab (temporary)
    ("GET", "/develop/photo-lab/item"): ADMIN,
    ("POST", "/develop/photo-lab/item"): ADMIN,          # appends a label line in the lab directory
    ("GET", "/develop/photo-lab/image"): ADMIN,          # only files / urls the lab manifest names
    ("GET", "/develop/photo-lab/agreement"): ADMIN,
    ("GET", "/develop/photo-lab/export"): ADMIN,
    ("GET", "/develop/photo-lab/strings"): ADMIN,        # D25: the interface strings beside their translation
    ("POST", "/develop/photo-lab/vote"): ADMIN,          # D30: a blind A / B vote line in the lab directory
    ("POST", "/develop/photo-lab/reveal"): ADMIN,        # D30: names the blind sides (a line, kept)
    ("GET", "/develop/costs"): ADMIN,
    ("POST", "/develop/costs/reprice"): ADMIN,
    # Harvest: starts a local process that drives the maker's Chrome — a maker tool, page included.
    ("GET", "/harvest"): ADMIN,
    ("GET", "/harvest/preview"): ADMIN,
    ("POST", "/harvest/start"): ADMIN,
    ("POST", "/harvest/stop"): ADMIN,
    ("GET", "/harvest/status"): ADMIN,
    ("POST", "/develop/enrich"): ADMIN,          # paid LLM calls
    ("POST", "/develop/engine"): ADMIN,
    ("POST", "/preferences/databases/new"): ADMIN,
    ("POST", "/preferences/databases/rename"): ADMIN,
    ("POST", "/preferences/databases/archive"): ADMIN,
    ("POST", "/dev/load-samples"): ADMIN,
    # FastAPI's generated API docs: maker tooling that maps the locked endpoints.
    ("GET", "/openapi.json"): ADMIN,
    ("GET", "/docs"): ADMIN,
    ("GET", "/docs/oauth2-redirect"): ADMIN,
    ("GET", "/redoc"): ADMIN,
}

_ACK_PATH = re.compile(r"^/develop/inbox/[^/]+/ack$")
_DUP_ACTIONS = {"/duplicates/confirm", "/duplicates/split", "/duplicates/merge", "/duplicates/dismiss"}
_API_DOCS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
_DATASET_ADMIN = {"/preferences/databases/new", "/preferences/databases/rename",
                  "/preferences/databases/archive"}


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def classify(method: str, path: str) -> str:
    """The single rule set the middleware enforces, on the request's routed path.

    Prefix rules (not a route lookup) so a FUTURE route under /develop or /dev is locked
    by default; ROUTE_POLICY + the completeness test keep every current route explicit."""
    m = (method or "").upper()
    if path == "/capture":
        return CAPTURE if m == "POST" else PUBLIC
    if _under(path, "/develop"):
        if m == "POST" and _ACK_PATH.match(path):
            return PUBLIC
        return ADMIN
    if _under(path, "/dev") or _under(path, "/harvest"):
        return ADMIN
    if path in ("/export", "/search/keys", "/capture/endpoint") or path in _DUP_ACTIONS or path in _API_DOCS:
        return ADMIN
    if path in _DATASET_ADMIN:
        return ADMIN
    if path == "/search" and m == "POST":
        return ADMIN
    return PUBLIC


# ---------------------------------------------------------------------------
# Token + credentials
# ---------------------------------------------------------------------------
def access_token() -> Optional[str]:
    """The configured shared token (env only), or None when access control is off."""
    tok = (os.environ.get(ENV_TOKEN) or "").strip()
    return tok or None


def auth_enabled() -> bool:
    return access_token() is not None


def session_value(token: str) -> str:
    """What the session cookie holds: a derived key, never the raw token."""
    return hmac.new(token.encode("utf-8"), SESSION_MSG, hashlib.sha256).hexdigest()


def capture_value(token: str) -> str:
    """The bookmarklet's credential: a key derived from the token (never the token) that opens
    ONLY ``POST /capture``. A bookmarklet runs inside the StreetEasy page and syncs with the
    browser's bookmarks, so what it carries must not unlock paid runs, key writes or /export.
    Rotating the token revokes it, like the session cookie."""
    return hmac.new(token.encode("utf-8"), CAPTURE_MSG, hashlib.sha256).hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def token_matches(given: str) -> bool:
    """Constant-time check of a typed/presented token against the configured one."""
    token = access_token()
    given = (given or "").strip()
    return token is not None and bool(given) and _same(given, token)


def presented_token(request) -> Optional[str]:
    """A token the request presents EXPLICITLY (X-Nest-Token, else Authorization: Bearer)."""
    val = request.headers.get(HEADER_NAME)
    if val is None:
        authz = request.headers.get("authorization") or ""
        if authz[:7].lower() == "bearer ":
            val = authz[7:]
    val = (val or "").strip()
    return val or None


def verify(request) -> bool:
    """True when the request may use a locked endpoint: access control is off, or it
    carries a valid header token or session cookie. Side-effect free (safe for templates)."""
    token = access_token()
    if token is None:
        return True
    presented = presented_token(request)
    if presented is not None and token_matches(presented):
        return True
    cookie = request.cookies.get(COOKIE_NAME)
    return bool(cookie) and _same(cookie, session_value(token))


def verify_capture(request) -> bool:
    """True when the request presents the capture-only key (header only, never a cookie).
    The middleware accepts it for POST /capture and nowhere else; ``verify`` never does."""
    token = access_token()
    presented = presented_token(request)
    return token is not None and presented is not None and _same(presented, capture_value(token))


def same_origin(request) -> bool:
    """False when the browser says this request was sent by ANOTHER site (a cross-site form
    POST — CSRF). Sec-Fetch-Site, which every current browser sends, decides when present:
    only 'same-origin' and 'none' (typed / bookmarked) pass. Without it an Origin header must
    name this host ('null' never does). A request with neither header (curl, a script, the
    test client) is not a browser-driven forgery and passes."""
    from urllib.parse import urlsplit

    site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if site:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        netloc = (urlsplit(origin.strip()).netloc or "").lower()
    except ValueError:
        return False
    return bool(netloc) and netloc == (request.headers.get("host") or "").strip().lower()


def wants_html(request) -> bool:
    return "text/html" in (request.headers.get("accept") or "").lower()


def is_https(request) -> bool:
    """Railway terminates TLS at its proxy, so trust X-Forwarded-Proto for the cookie's
    Secure flag (spoofing it only makes the attacker's own cookie stricter)."""
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return (proto or request.url.scheme) == "https"


def safe_next(nxt, default: str = "/") -> str:
    """A same-site redirect target: must start with a single '/', never '//' or '/\\'
    (both mean another host to a browser), and carry no backslash or control/space
    character (browsers strip tabs/newlines, which could turn '/\\t/x' into '//x')."""
    s = str(nxt or "")
    if not s.startswith("/") or s.startswith("//"):
        return default
    if any(c == "\\" or ord(c) < 0x21 or ord(c) == 0x7F for c in s):
        return default
    return s


# ---------------------------------------------------------------------------
# In-memory rate limiting (one worker, like app._rate_ok) — slows noise from wrong tokens.
# Keyed on the connection's client address (a spoofable header is not used). Behind
# Railway's proxy that address may be SHARED by every visitor, so only FAILURES are counted
# and a valid credential is always checked first and never refused: a stranger's wrong
# guesses must never lock the maker's extension, bookmarklet, hub sync or log-in out. The
# token's length is what resists guessing (see warn_if_weak_token).
# ---------------------------------------------------------------------------
class RateLimiter:
    _SWEEP_OVER = 1024          # keys kept before idle ones are swept (bounds memory)

    def __init__(self, max_hits: int, window: float = 60.0):
        self.max_hits = max_hits
        self.window = window
        self._hits: dict = {}

    def _prune(self, q: list) -> list:
        cutoff = time.time() - self.window
        while q and q[0] < cutoff:
            q.pop(0)
        return q

    def blocked(self, key: str) -> bool:
        """At or over budget (does not record a hit, and never adds a key)."""
        key = key or "?"
        q = self._hits.get(key)
        if q is None:
            return False
        if not self._prune(q):
            del self._hits[key]                        # an idle key is dropped, not kept forever
            return False
        return len(q) >= self.max_hits

    def hit(self, key: str) -> bool:
        """Record one hit; False if the budget was already spent (the hit is not recorded)."""
        key = key or "?"
        if len(self._hits) > self._SWEEP_OVER:
            for k in [k for k, q in self._hits.items() if not self._prune(q)]:
                del self._hits[k]
        q = self._prune(self._hits.setdefault(key, []))
        if len(q) >= self.max_hits:
            return False
        q.append(time.time())
        return True

    def clear(self) -> None:
        self._hits.clear()


LOGIN_LIMIT = RateLimiter(10, 60.0)          # POST /login attempts per client per minute
TOKEN_FAIL_LIMIT = RateLimiter(20, 60.0)     # wrong X-Nest-Token / Bearer tokens per client per minute


def client_key(request) -> str:
    return request.client.host if request.client else "?"


MIN_TOKEN_LENGTH = 24


def warn_if_weak_token() -> bool:
    """Log a warning at startup when the configured token is short: wrong guesses are only
    throttled, and a valid token is never refused, so a guessable token is the real weakness.
    Returns True when it warned."""
    token = access_token()
    if token is None or len(token) >= MIN_TOKEN_LENGTH:
        return False
    import logging

    logging.getLogger("nest").warning(
        "NEST_ACCESS_TOKEN is only %d characters; use a long random value "
        "(python -c 'import secrets; print(secrets.token_urlsafe(32))').", len(token))
    return True
