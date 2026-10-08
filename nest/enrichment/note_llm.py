"""G18 §3.4 / §3.11 — the LLM half of reading a listing description: ONE listing at a time.

The pure pieces (schema, prompt, gates, reconciler) live in ``note_evidence``; the write policy
(ladder, currency rule, human lock) lives in ``data_foundation.apply_note_evidence``. This module
joins them to the logged choke point (``sources.llm``) and is the only G18 code that spends:

- ``extract`` makes ONE call through ``complete_json`` (strict schema, ``timeout=60``,
  ``max_retries=0`` so every attempt is the caller's own, logged and ledgered one,
  ``reasoning_effort='low'``, ledger step ``note-evidence``) and returns a typed ``Outcome``:
  'ok' with the RAW parsed output (an empty fact list is a success), or 'failed' / 'no_key' /
  'empty' with the reason. Retries are the caller's (the note job: backoff, at most 3).
- The cache is ``attributes.note_evidence.llm`` = ``{status: 'read', text_hash, prompt_version,
  model, raw, at}``: the raw output BEFORE the gates, keyed by (text_hash, PROMPT_VERSION,
  model), so a gate or reconciler fix re-gates it at $0. A failure is never cached.
- ``read_listing`` is the apply protocol for one listing (§3.11): read the text and the cache
  key, CLOSE the connection, call the model with no transaction open, then ``BEGIN IMMEDIATE``,
  re-read the row, store NOTHING if its text changed meanwhile, else hand the raw output to
  ``apply_note_evidence`` (gates -> reconcile -> the full write policy against the fresh row),
  commit, and rescore that one listing.

Nothing here runs at start-up, on a dataset switch, a backfill or a sync: only the note job
(after a live capture, or the maker's confirmed button) and the two development scripts call it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import note_evidence as ne

STEP = "note-evidence"            # the api_usage step (the Costs page line)
TIMEOUT_S = 60
MAX_RETRIES = 0                   # the SDK never retries silently: each attempt is visible
REASONING_EFFORT = "low"
MAX_CHARS = 4000                  # automatic readings only; a longer text waits for the maker
MAX_ATTEMPTS = 3
BACKOFF_S = (30, 120)             # wait before the 2nd and the 3rd attempt
# Rough token sizes for the spend ESTIMATE (never the bill): the prompt + schema are sent with
# every text (~4 characters a token); a low-effort reply with its reasoning is 400-1500 tokens.
_FIXED_CHARS = len(ne.SYSTEM_PROMPT) + len(json.dumps(ne.EXTRACT_SCHEMA))
OUT_TOKENS_LOW, OUT_TOKENS_HIGH = 400, 1500


@dataclass
class Outcome:
    """One attempt: ``status`` 'ok' (``raw`` is the parsed output) | 'failed' | 'no_key' |
    'empty'. ``called`` says whether a request was actually sent (and ledgered)."""

    status: str
    raw: Optional[dict] = None
    model: Optional[str] = None
    error: Optional[str] = None
    called: bool = False
    meta: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def model_for(provider, settings=None) -> str:
    """The model id the cache key uses: the provider's own, else the ``llm_model`` setting."""
    from ..sources import llm

    name = None
    try:
        name = provider.model_name() if provider is not None and hasattr(provider, "model_name") else None
    except Exception:
        name = None
    return name or (settings or {}).get(llm.MODEL_SETTING) or llm.DEFAULT_MODEL


def extract(provider, repo, text, listing_id=None, settings=None) -> Outcome:
    """ONE LLM reading of ``text`` through the logged choke point (§3.4). Returns an Outcome;
    never raises. The raw output is returned BEFORE any gate (the cache holds it as is)."""
    from ..sources import llm

    model = model_for(provider, settings)
    if not (text or "").strip():
        return Outcome("empty", model=model, error="no text to read")
    try:
        if provider is None or not provider.available(settings):
            return Outcome("no_key", model=model, error="no API key")
    except Exception as exc:
        return Outcome("no_key", model=model, error=f"{type(exc).__name__}")
    try:
        raw = provider.complete_json(repo, ne.LLM_PURPOSE, listing_id, ne.SYSTEM_PROMPT, text,
                                     ne.EXTRACT_SCHEMA, timeout=TIMEOUT_S, max_retries=MAX_RETRIES,
                                     reasoning_effort=REASONING_EFFORT, step=STEP,
                                     raise_on_error=True)
    except llm.LLMCallFailed as exc:
        status = "no_key" if exc.kind == "no_key" else "empty" if exc.kind == "empty" else "failed"
        return Outcome(status, model=model, error=exc.message[:240],
                       called=exc.kind in ("error", "unparsable"))
    except Exception as exc:                      # a provider that raises anything else
        return Outcome("failed", model=model, error=f"{type(exc).__name__}: {str(exc)[:200]}",
                       called=True)
    if not isinstance(raw, dict) or not isinstance(raw.get("facts"), list):
        return Outcome("failed", model=model, error="the reply was not the expected JSON", called=True)
    return Outcome("ok", raw=raw, model=model, called=True)


# --- the cache and the per-row LLM state ---------------------------------------------------- #
def llm_state(attrs) -> dict:
    """``attributes.note_evidence.llm`` (or {})."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    st = ne_.get("llm") if isinstance(ne_, dict) else None
    return st if isinstance(st, dict) else {}


def cache_hit(state, thash, model) -> bool:
    """True when ``state`` holds a successful raw reading of THIS text under the current
    prompt version and ``model`` — the (text_hash, PROMPT_VERSION, model) cache key."""
    return (isinstance(state, dict) and state.get("status") == "read"
            and state.get("text_hash") == thash and state.get("prompt_version") == ne.PROMPT_VERSION
            and state.get("model") == model and isinstance(state.get("raw"), dict))


def _parse_time(value) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def due(state, now: Optional[datetime] = None) -> bool:
    """A retry is due once its ``next_at`` has passed (no ``next_at``: at once)."""
    t = _parse_time(state.get("next_at")) if isinstance(state, dict) and state.get("next_at") else None
    return t is None or t <= (now or datetime.now(timezone.utc))


def wait_seconds(state, now: Optional[datetime] = None) -> float:
    t = _parse_time(state.get("next_at")) if isinstance(state, dict) and state.get("next_at") else None
    if t is None:
        return 0.0
    return max(0.0, (t - (now or datetime.now(timezone.utc))).total_seconds())


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def failure_state(prior, thash, outcome: Outcome, now: datetime) -> dict:
    """The llm state after a failed attempt (§3.11). An 'owed' row stays owed until its 3rd
    failure, then reads 'failed' ("reading failed — retry" on /develop); any other row reads
    'failed' at once (the maker's run retries it in-run). The next try waits ``BACKOFF_S``."""
    same = isinstance(prior, dict) and prior.get("text_hash") == thash
    status = prior.get("status") if same else None
    attempts = int(prior.get("attempts") or 0) if same and status in ("owed", "failed") else 0
    attempts += 1
    st = {"status": "failed", "text_hash": thash, "attempts": attempts,
          "error": (outcome.error or "failed")[:240], "failed_at": _iso(now), "model": outcome.model}
    if status == "owed" and attempts < MAX_ATTEMPTS:
        st["status"] = "owed"
    # The next attempt (the job's own retry, or a maker's run) always waits a little.
    st["next_at"] = _iso(now + timedelta(seconds=BACKOFF_S[min(attempts, len(BACKOFF_S)) - 1]))
    return st


def estimate_cost(texts, model, settings=None) -> dict:
    """``{count, low, high}`` — the ESTIMATED dollars of reading ``texts`` once each (usage x
    the price table in ``costs``; never the provider's bill)."""
    from .. import costs

    pricing = costs.get_pricing(settings)
    low = high = 0.0
    n = 0
    for t in texts:
        n += 1
        tin = (_FIXED_CHARS + len(t or "")) / 4.0
        low += costs.estimate_cost("openai", model, tin, OUT_TOKENS_LOW, pricing=pricing)
        high += costs.estimate_cost("openai", model, tin, OUT_TOKENS_HIGH, pricing=pricing)
    return {"count": n, "low": round(low, 4), "high": round(high, 4)}


# --- the apply protocol (§3.11) ------------------------------------------------------------- #
def _row_attrs(conn, listing_id):
    from .. import data_foundation as df

    row = conn.execute("SELECT attributes FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        return None, None
    return row, df._load_attrs(row["attributes"])


def readable_text(attrs):
    """(text, text_hash) of the description G18 recorded for this listing, or (None, None)."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    if not isinstance(ne_, dict):
        return None, None
    text = ne_.get("text")
    if not isinstance(text, str) or not text.strip():
        return None, None
    thash = ne.text_hash(text)
    if ne_.get("text_hash") not in (None, thash):
        return None, None
    return text, thash


def read_listing(repo, listing_id, provider, settings=None, *, auto=False, gate=None, model=None,
                 rescore=True, now=None) -> dict:
    """Read ONE listing's recorded description with the LLM and apply it (§3.11 protocol).

    ``auto`` = the automatic job: only a row whose llm state is 'owed' (a live capture asked)
    and whose text is at most MAX_CHARS is read. ``gate()`` is called right before the paid
    call (the daily cap); False stops with status 'capped'. Returns ``{listing_id, status,
    called, ...}`` — status: gone | no_text | skipped (non-residential) | off (the dataset's
    LLM switch) | not_owed | too_long | cached | no_key | capped | read | failed |
    text_changed (re-captured while the model was reading: nothing stored)."""
    from .. import data_foundation as df

    out = {"listing_id": listing_id, "status": None, "called": False}
    model = model or model_for(provider, settings)
    # 1. read the text and the cache key, then CLOSE the connection
    conn = repo._conn()
    try:
        row, attrs = _row_attrs(conn, listing_id)
        enabled = df.note_llm_enabled(conn)
    finally:
        conn.close()
    if row is None or attrs is None:
        return {**out, "status": "gone"}
    text, thash = readable_text(attrs)
    if text is None:
        return {**out, "status": "no_text"}
    if (attrs.get("note_evidence") or {}).get("skipped"):
        return {**out, "status": "skipped"}
    if not enabled:
        return {**out, "status": "off"}
    state = llm_state(attrs)
    if cache_hit(state, thash, model):
        return {**out, "status": "cached"}
    if auto:
        if not (state.get("status") == "owed" and state.get("text_hash") == thash):
            return {**out, "status": "not_owed"}
        if len(text) > MAX_CHARS:
            return {**out, "status": "too_long"}
    if gate is not None and not gate():
        return {**out, "status": "capped"}
    # 2. the call, with no transaction (and no connection) open
    outcome = extract(provider, repo, text, listing_id, settings)
    out["called"] = outcome.called
    if outcome.status in ("no_key", "empty"):
        return {**out, "status": "no_key" if outcome.status == "no_key" else "no_text",
                "error": outcome.error}
    when = now or datetime.now(timezone.utc)
    # 3. BEGIN IMMEDIATE, re-read, compare the text, apply under the full write policy
    conn = repo._conn()
    res = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        row2, attrs2 = _row_attrs(conn, listing_id)
        text2, thash2 = readable_text(attrs2) if attrs2 is not None else (None, None)
        if row2 is None or thash2 != thash:
            conn.rollback()
            return {**out, "status": "text_changed", "error": outcome.error}
        if outcome.ok:
            res = df.apply_note_evidence(conn, listing_id, llm={
                "status": "read", "raw": outcome.raw, "model": outcome.model,
                "prompt_version": ne.PROMPT_VERSION, "text_hash": thash, "at": _iso(when)}, log=True)
        else:
            prior = llm_state(attrs2)
            if prior.get("status") == "read" and prior.get("text_hash") == thash:
                # A re-read under another prompt / model failed: the earlier reading stands.
                retry = failure_state(prior.get("retry") or {"text_hash": thash, "status": "failed"},
                                      thash, outcome, when)
                attrs2["note_evidence"]["llm"] = {**prior, "retry": retry}
                conn.execute("UPDATE listings SET attributes = ? WHERE id = ?",
                             (json.dumps(attrs2, ensure_ascii=False), listing_id))
            else:
                res = df.apply_note_evidence(conn, listing_id,
                                             llm=failure_state(prior, thash, outcome, when), log=True)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    out["status"] = "read" if outcome.ok else "failed"
    if not outcome.ok:
        out["error"] = outcome.error
    if res is not None:
        out["changes"] = res.get("changes") or {}
        out["conflicts_new"] = len(res.get("conflicts_new") or [])
    if rescore and res is not None and res.get("wrote"):
        from .. import services

        listing = repo.get_listing(listing_id)
        if listing is not None:
            services.score_and_store(repo, listing, log=False)
    return out
