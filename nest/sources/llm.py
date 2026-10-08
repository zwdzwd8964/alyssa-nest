"""LLM provider adapter (G8 — the brain, phase 1; North Star v1.4).

Mirrors ``nest/sources/routing.py``: one provider, ONE logged choke-point, graceful
degrade. Provider: OpenAI (a GPT-5 tier, model id configurable in settings). Three hard
gates live here, by construction:

- **I5 (explainability).** The LLM NEVER emits a ranking number — this adapter returns
  grounded FEATURES + draft prose only; the transparent scoring function decides the
  ``total``. There is deliberately no scoring method on this class.
- **I3 (transparency floor).** EVERY call is logged to ``decision_log`` AT SEND TIME
  (before the request), through ONE choke-point, so a call that leaves and then fails is
  still recorded. ``event_type="outbound_llm"``; the key and the full text are NEVER
  echoed into the log.
- **I1 (mission fidelity).** The choke-point accepts ONLY the text to analyze + a JSON
  schema — a Listing / Preference / settings object can never be passed in, so income /
  weights / feedback are structurally unshippable. G8 extraction needs only listing text.

Graceful degrade: ``available()`` is False without a key, so the whole LLM path no-ops
and Nest falls back to ``weighted_rule_v0``. A network / API error is caught; Nest never
crashes on this path. A strict JSON schema (structured outputs) keeps extraction stable.

G18 (additive): ``complete_json`` takes optional ``timeout``, ``max_retries``,
``reasoning_effort`` and ``step`` keywords, passed to the client ONLY when given (G8's call is
unchanged), and ``raise_on_error=True`` turns a failure into a typed ``LLMCallFailed`` (G8
keeps receiving None). EVERY attempt that reaches the API is ledgered in ``api_usage``: real
usage on a reply, zero tokens and ``status='failed'`` when the request raised (its cost is
unknown, never invented).
"""
from __future__ import annotations

import json

from ..config import get_secret
from ..models import DecisionLog

LLM_KEY = "openai_api_key"          # env NEST_OPENAI_API_KEY or setting secret_openai_api_key
MODEL_SETTING = "llm_model"
DEFAULT_MODEL = "gpt-5-mini"


DEFAULT_STEP = "llm-enrich"            # the api_usage step of a call that names none (G8)


class LLMCallFailed(Exception):
    """G18: the typed failure of ONE call, raised only for a caller that asks for it
    (``raise_on_error=True``). ``kind``: 'no_key' (nothing was sent), 'empty' (no text, nothing
    sent), 'error' (the request raised: timeout, network, API) or 'unparsable' (a reply came
    back that is not JSON). A successful parse — even ``{"facts": []}`` — is never a failure."""

    def __init__(self, kind, message=""):
        super().__init__(message or kind)
        self.kind = kind
        self.message = message or kind


class LLMProvider:
    name = "base"

    def available(self, settings=None) -> bool:
        return False

    def model_name(self):
        """The model id a call would use (None when no model is configured)."""
        return None

    def complete_json(self, repo, purpose, listing_id, system, user_text, schema, *,
                      timeout=None, max_retries=None, reasoning_effort=None, step=None,
                      raise_on_error=False):
        if raise_on_error:
            raise LLMCallFailed("no_key", "no LLM provider is configured")
        return None


class NullLLMProvider(LLMProvider):
    """No key / no provider — every call no-ops so the caller uses the rule scorer."""

    name = "null"


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, settings=None):
        self._settings = settings or {}

    def available(self, settings=None) -> bool:
        s = settings if settings is not None else self._settings
        return get_secret(LLM_KEY, s) is not None

    def _model(self) -> str:
        return self._settings.get(MODEL_SETTING) or DEFAULT_MODEL

    def model_name(self):
        return self._model()

    # -- the ONE logged choke-point (all OpenAI traffic passes through it) ----
    def complete_json(self, repo, purpose, listing_id, system, user_text, schema, *,
                      timeout=None, max_retries=None, reasoning_effort=None, step=None,
                      raise_on_error=False):
        """Return a parsed dict from a strict structured-output completion, or None.
        Logs the attempt AT SEND TIME so a failed call is still recorded (I3).

        G18 keywords, each passed on ONLY when given (so G8's call and its test client are
        unchanged): ``timeout`` / ``max_retries`` go to the client (``max_retries=0`` makes
        every attempt the caller's own, visible one), ``reasoning_effort`` to the request,
        ``step`` names the api_usage row (default 'llm-enrich'). ``raise_on_error=True``
        raises ``LLMCallFailed`` instead of returning None. Every attempt that reaches the
        API is ledgered — a failed one with zero tokens and status 'failed'."""
        model = self._model()
        step = step or DEFAULT_STEP
        if repo is not None:
            repo.log_decision(DecisionLog(          # AT SEND TIME (before the request)
                event_type="outbound_llm",
                summary=f"Sent listing text to OpenAI ({model}) for {purpose}.",
                listing_id=listing_id,
                # never the key, never the full text — only what is auditable + safe
                payload={"provider": "openai", "model": model, "purpose": purpose,
                         "listing_id": listing_id, "chars": len(user_text or "")},
            ))
        key = get_secret(LLM_KEY, self._settings)
        if not key or not (user_text or "").strip():
            if raise_on_error:
                raise LLMCallFailed("no_key" if not key else "empty",
                                    "no API key" if not key else "no text to read")
            return None
        client_kw = {k: v for k, v in (("timeout", timeout), ("max_retries", max_retries))
                     if v is not None}
        create_kw = {"reasoning_effort": reasoning_effort} if reasoning_effort is not None else {}
        try:
            from openai import OpenAI

            client = OpenAI(api_key=key, **client_kw)   # key goes to OpenAI ONLY, never logged
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user_text}],
                response_format={"type": "json_schema",
                                 "json_schema": {"name": "extraction", "schema": schema, "strict": True}},
                **create_kw,
            )
        except Exception as exc:
            # No reply: the cost is unknown (often nothing was billed) — ledgered as a failed
            # attempt with zero tokens, never an invented estimate (G18; I3 every attempt).
            self._ledger(repo, step, model, purpose, listing_id, status="failed")
            if raise_on_error:
                raise LLMCallFailed("error", f"{type(exc).__name__}: {str(exc)[:200]}") from None
            return None                             # the attempt was logged; caller degrades
        try:                                        # G12: settle real token usage -> api_usage ledger
            from ..costs import usage_from_openai

            ti, to = usage_from_openai(resp)
        except Exception:
            ti, to = 0, 0
        self._ledger(repo, step, model, purpose, listing_id, tokens_in=ti, tokens_out=to)
        try:
            content = resp.choices[0].message.content
            return json.loads(content) if content else None
        except Exception as exc:
            if raise_on_error:
                raise LLMCallFailed("unparsable", f"{type(exc).__name__}: {str(exc)[:200]}") from None
            return None

    def _ledger(self, repo, step, model, purpose, listing_id, tokens_in=0, tokens_out=0, status="ok"):
        """One api_usage row per attempt; best-effort (a monitoring write never breaks a call)."""
        try:
            from ..costs import record_usage

            record_usage(repo, provider="openai", step=step, model=model, tokens_in=tokens_in,
                         tokens_out=tokens_out, purpose=purpose, listing_id=listing_id,
                         status=status, settings=self._settings)
        except Exception:
            pass


def get_provider(settings) -> LLMProvider:
    """The active LLM provider — OpenAI when a key is present, else a Null provider whose
    calls no-op so the caller uses the transparent rule scorer (graceful degrade)."""
    if get_secret(LLM_KEY, settings) is not None:
        return OpenAIProvider(settings)
    return NullLLMProvider()
